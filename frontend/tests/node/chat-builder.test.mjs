import assert from 'node:assert/strict'
import path from 'node:path'
import test, { describe } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const FRONTEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')

async function loadChatBuilder() {
  const stubs = {
    'stub:api': 'const f=(g)=>new Proxy({},{get:(_,k)=>(...a)=>g()[k](...a)});export const api=new Proxy({},{get:(_,k)=>["engine","studioTools","studioSkills"].includes(k)?f(()=>globalThis.__chatBuilderMocks.api[k]):(...a)=>globalThis.__chatBuilderMocks.api[k](...a)})',
    'stub:liveData': 'export const refreshRegistry=(...a)=>globalThis.__chatBuilderMocks.refreshRegistry(...a),refreshSkills=(...a)=>globalThis.__chatBuilderMocks.refreshSkills(...a),refreshTeams=(...a)=>globalThis.__chatBuilderMocks.refreshTeams(...a),refreshEvals=(...a)=>globalThis.__chatBuilderMocks.refreshEvals(...a)',
    'stub:engineStatus': 'export const refreshEngineAgents=(...a)=>globalThis.__chatBuilderMocks.refreshEngineAgents(...a)',
    'stub:connectApps': 'export const appConnections={catalog:{current:(...a)=>globalThis.__chatBuilderMocks.connectApps.catalog.current(...a),subscribe:(...a)=>globalThis.__chatBuilderMocks.connectApps.catalog.subscribe(...a)},connect:(...a)=>globalThis.__chatBuilderMocks.connectApps.connect(...a),detach:(...a)=>globalThis.__chatBuilderMocks.connectApps.detach(...a)}',
    'stub:placeOpener': 'export const openPlace=(...a)=>globalThis.__chatBuilderMocks.openPlace(...a);export const subscribeChatShown=()=>()=>{};export const chatShownNow=()=>globalThis.__chatBuilderMocks.chatShown!==false',
  }
  const result = await build({
    stdin: { contents: "export * from '../../src/features/chat/chatBuilder.js'; export { openProvider } from '../../src/features/connect-apps/openStep.js'", resolveDir: import.meta.dirname },
    bundle: true, format: 'esm', platform: 'node', write: false, jsx: 'automatic',
    // 로고 지도(lib/agentLogos.js)는 그림을 Vite 의 `import.meta.glob` 으로 묶는다 - 여기서는 빈 표다
    define: { 'import.meta.glob': 'emptyGlob', 'import.meta.env': '{}' }, banner: { js: 'const emptyGlob = () => ({});' },
    plugins: [{
      name: 'chat-builder-stubs',
      setup(b) {
        b.onResolve({ filter: /api\.js$/ }, () => ({ path: 'stub:api', namespace: 'stub' }))
        b.onResolve({ filter: /liveData\.js$/ }, () => ({ path: 'stub:liveData', namespace: 'stub' }))
        b.onResolve({ filter: /engineStatus\.js$/ }, () => ({ path: 'stub:engineStatus', namespace: 'stub' }))
        b.onResolve({ filter: /appConnections\.js$/ }, (args) => (args.importer.endsWith('chatBuilder.js') ? { path: path.join(FRONTEND_DIR, 'src/features/chat/appConnections.js') } : { path: 'stub:connectApps', namespace: 'stub' }))
        b.onResolve({ filter: /placeOpener\.js$/ }, () => ({ path: 'stub:placeOpener', namespace: 'stub' }))
        b.onLoad({ filter: /^stub:/, namespace: 'stub' }, ({ path: id }) => ({ contents: stubs[id] || '' }))
      },
    }],
  })
  return import(`data:text/javascript;base64,${Buffer.from(result.outputFiles[0].text).toString('base64')}`)
}

const AGENT = { id: 'email_helper', name: 'Email Draft Assistant', description: 'Drafts clear email replies.', instructions: 'Keep replies concise and polite.', access: 'read', delegatable: true }
const PLACE = { base: 'claude', model: 'claude-sonnet-4' }

function resetMocks(overrides = {}) {
  const { api: apiOverrides, connectApps: connectOverrides, ...rest } = overrides
  const calls = []
  globalThis.__chatBuilderMocks = {
    calls,
    api: {
      engine: { createAgent: async () => { calls.push('createAgent'); return { agentId: AGENT.id } }, agents: async () => ({ agents: [] }) },
      agentSystemPrompt: async () => ({ text: '', version: 'v1' }),
      saveAgentSystemPrompt: async (...a) => { calls.push(['saveAgentSystemPrompt', ...a]) },
      saveRosterAgent: async (...a) => { calls.push(['saveRosterAgent', ...a]); return { id: a[0].id } },
      deleteRosterAgent: async (...a) => { calls.push(['deleteRosterAgent', ...a]) },
      rosterAgent: async () => { throw Object.assign(new Error('not found'), { status: 404 }) },
      apiKeys: async () => ({ keys: [] }),
      ...apiOverrides,
    },
    refreshEngineAgents: async () => { calls.push('refreshEngineAgents') },
    refreshRegistry: async (force) => { calls.push(['refreshRegistry', force]) },
    refreshSkills: async () => {}, refreshTeams: async () => {}, refreshEvals: async () => {}, openPlace: () => {},
    connectApps: { catalog: { current: () => [], subscribe: () => () => {} }, connect: async () => {}, detach: async () => {}, ...connectOverrides },
    ...rest,
  }
  return globalThis.__chatBuilderMocks
}

test('confirms a committed team before the list refresh ends and verifies an interrupted write by plan', async () => {
  const { chatBuilder } = await loadChatBuilder()
  const team = { id: 'editors', name: 'Editors', goal: 'Review', lead: 'editor', members: [{ agent: 'editor', role: 'Reviewer' }] }
  const server = new Map()
  const refresh = Promise.withResolvers()
  const started = Promise.withResolvers()
  resetMocks({
    api: {
      saveStructure: async (doc) => { server.set(doc.meta.id, doc) },
      structure: async (id) => {
        if (!server.has(id)) throw Object.assign(new Error('Not found'), { status: 404 })
        return server.get(id)
      },
    },
    refreshTeams: async () => { started.resolve(); await refresh.promise },
  })
  let complete = false
  const pending = chatBuilder.saveTeam(team).then(() => { complete = true })
  try {
    await started.promise
    await new Promise((resolve) => setImmediate(resolve))
    assert.equal(complete, true)
    assert.equal(await chatBuilder.matchesStructure(team), true)
    assert.equal(await chatBuilder.matchesStructure({ ...team, name: 'Other' }), false)
    assert.equal(await chatBuilder.matchesStructure({ ...team, id: 'missing' }), false)
  } finally {
    refresh.resolve()
    await pending
  }
})

test('a conflicting team or workflow ID succeeds only for the same document', async () => {
  const { chatBuilder } = await loadChatBuilder()
  const plan = { id: 'editors', name: 'Editors' }
  const team = { ...plan, goal: 'Review', lead: 'editor', members: [{ agent: 'editor', role: 'Lead' }] }
  const workflow = { ...plan, description: 'Review', steps: [{ id: 'review', agent: 'editor', name: 'Review', task: 'Read', after: [] }] }
  for (const [kind, save] of [['team', () => chatBuilder.saveTeam(team)], ['workflow', () => chatBuilder.saveWorkflow(workflow)]]) {
    let existing
    resetMocks({ api: {
      saveStructure: async (doc) => {
        existing ??= structuredClone(doc)
        throw Object.assign(new Error('This document changed. Reload or merge it before saving'), { status: 409 })
      },
      structure: async () => existing,
    } })
    await save()
    existing.meta.name = 'Archive'
    await assert.rejects(save(), { cause: `A ${kind} with this ID already exists` })
  }
})

for (const status of [404, 503]) {
  test(`a repository lock keeps its reason when reading the team returns ${status}`, async () => {
    const { chatBuilder } = await loadChatBuilder()
    const team = { id: 'editors', name: 'Editors', goal: 'Review', lead: 'editor', members: [{ agent: 'editor', role: 'Lead' }] }
    const reason = 'This Repository is being edited. Try again'
    resetMocks({ api: {
      saveStructure: async () => { throw Object.assign(new Error(reason), { status: 409 }) },
      structure: async () => { throw Object.assign(new Error('Cannot read team'), { status }) },
    } })
    await assert.rejects(chatBuilder.saveTeam(team), { cause: reason })
  })
}

test('a team lets the members its card named take work before it is saved, and is not saved when that fails', async () => {
  const { chatBuilder } = await loadChatBuilder()
  const team = { id: 'editors', name: 'Editors', goal: 'Review', lead: 'codex', members: [{ agent: 'codex', role: 'Lead' }, { agent: 'editor', role: 'Reviewer' }] }
  const world = (setAgent) => resetMocks({ api: { saveStructure: async (doc) => { calls.push(['saveStructure', doc.meta.id]) }, engine: { setAgent } } })
  let { calls } = world(async (...args) => { calls.push(['setAgent', ...args]) })
  await chatBuilder.saveTeam(team, ['editor'])
  assert.deepEqual(calls, [['setAgent', 'editor', { delegatable: true }], 'refreshEngineAgents', ['saveStructure', 'editors']])
  ;({ calls } = world(async () => { throw Object.assign(new Error('Editor is gone'), { status: 404 }) }))
  await assert.rejects(chatBuilder.saveTeam(team, ['editor']), { cause: 'Editor is gone' })
  assert.deepEqual(calls, [])
})

test('chatBuilder.saveSkill registers a builder skill and refreshes Studio after the save', async () => {
  const { chatBuilder } = await loadChatBuilder()
  const { calls } = resetMocks({
    api: { createSkill: async (body) => calls.push(body) },
    refreshSkills: async (force) => calls.push(['refreshSkills', force]),
  })
  const skill = { name: 'diff', title: 'Check a diff', description: 'Review', tools: 'git', task: 'Inspect', procedure: 'Read', checks: 'Verify' }
  await chatBuilder.saveSkill({ ...skill, whenToUse: 'Before a merge' })
  assert.deepEqual(calls, [
    { fields: { ...skill, when_to_use: 'Before a merge' }, source: 'builder' },
    ['refreshSkills', true],
  ])
})

test('the builder passes the requested attachment with the skill or tool in one call', async () => {
  const { chatBuilder } = await loadChatBuilder()
  const { calls } = resetMocks({
    api: {
      createSkill: async (body) => calls.push(body),
      studioTools: { create: async (body) => calls.push(body) },
    },
  })
  const target_agent_id = 'reviewer'
  const tool = { id: 'tag', name: 'Make tag', description: 'Tag', operation: 'template', expression: '#{{text}}', target_agent_id }
  await chatBuilder.saveSkill({ name: 'review', title: 'Review', target_agent_id })
  await chatBuilder.saveTool(tool)
  assert.equal(calls[0].target_agent_id, target_agent_id)
  assert.equal(calls[0].fields.name, 'review')
  assert.deepEqual(calls[1], { ...tool, source: 'builder' })
})

test('chatBuilder.saveTool changes the saved tool a version names, also when the first answer was lost', async () => {
  const { chatBuilder } = await loadChatBuilder()
  const tool = { id: 'gear_ratio', name: 'Gear ratio', description: 'Ratio', operation: 'script', expression: 'def run(): ...', tests: [{ about: 'a', arguments: {}, expect: 1 }] }
  const saved = { ...tool, version: 'b'.repeat(64), attachedAgentIds: [] }
  const { calls } = resetMocks({ api: { studioTools: {
    create: async (body) => calls.push(body),
    update: async (id, body) => { calls.push([id, body]); throw Object.assign(new Error('This tool changed'), { status: 409 }) },
    get: async () => saved,
  } } })
  await chatBuilder.saveTool({ ...tool, baseVersion: 'a'.repeat(64) })
  const { id, ...fields } = tool
  assert.deepEqual(calls[0], [id, { ...fields, baseVersion: 'a'.repeat(64) }])
  // 다른 코드가 서 있으면 놓친 답이 아니라 그 사이의 변경이다
  await assert.rejects(() => chatBuilder.saveTool({ ...tool, expression: 'def run(): return 1', baseVersion: 'a'.repeat(64) }), (error) => {
    assert.match(error.message, /^Couldn't save Gear ratio/)
    assert.equal(error.cause, 'This tool changed')
    return true
  })
})

test('chatBuilder.knownApp names the app of a server Nabla knows and leaves a custom server alone', async () => {
  resetMocks()
  const { chatBuilder } = await loadChatBuilder()
  const github = chatBuilder.knownApp('github', 'github')
  assert.equal(github.name, 'GitHub')
  assert.equal(chatBuilder.knownApp('mcp-server-github', 'Our GitHub').icon, github.icon)
  assert.equal(chatBuilder.knownApp('house_notes', 'House notes'), null)
})

test('chatBuilder.knownTool names the tool a guide is about and leaves every other skill alone', async () => {
  resetMocks()
  const { chatBuilder } = await loadChatBuilder()
  const blender = chatBuilder.knownTool('use_blender', 'Using Blender')
  assert.equal(blender.name, 'Blender')
  assert.equal(typeof blender.icon, 'function')
  assert.deepEqual(chatBuilder.knownTool('use_blender', 'Blender 사용법'), blender)
  assert.equal(chatBuilder.knownTool('use_davinci_resolve', 'Edit in Resolve').name, 'DaVinci Resolve')
  // 남의 마크를 빌린 도구의 이름은 제목이 말한다
  assert.equal(chatBuilder.knownTool('use_openai_images', 'Using OpenAI images').name, 'OpenAI images')
  // 마크가 없는 도구
  assert.deepEqual(chatBuilder.knownTool('use_higgsfield', 'Using Higgsfield'), { name: 'Higgsfield', icon: null })
  assert.deepEqual(chatBuilder.knownTool('use_higgsfield', 'Higgsfield 사용법'), { name: 'Higgsfield', icon: null })
  assert.equal(chatBuilder.knownTool('weekly_report', 'Weekly report'), null)
})

describe('chatBuilder.saveAgent', () => {
  test('saves only the selected Studio tools, profile and effort and returns a launch receipt', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const approved = { id: 'format_title', title: 'Title', description: 'Format the title.', template: '{{title|upper}}' }
    let request
    resetMocks({ api: { engine: { createAgent: async (body) => {
      request = body
      return { agentId: body.id, instanceId: 'nabla-' + body.id, enabled: true, refusal: null }
    } } } })
    const receipt = await chatBuilder.saveAgent({
      ...AGENT, profileIcon: 'pen', profileColor: 'amber', profileHead: 'egg', tools: ['docs'],
      items: [
        { ...approved, kind: 'tool', mode: 'create', selected: true },
        { ...approved, id: 'skipped', kind: 'tool', mode: 'create', selected: false },
      ],
    }, { ...PLACE, effort: 'high' })
    assert.deepEqual(request.studioTools, [approved])
    assert.deepEqual(request.mcp, ['docs'])
    assert.equal(request.profileIcon, 'pen')
    assert.equal(request.profileColor, 'amber')
    assert.equal(request.profileHead, 'egg')
    assert.equal(request.effort, 'high')
    assert.equal(request.model, PLACE.model)
    assert.deepEqual(receipt, { agentId: AGENT.id, instanceId: 'nabla-' + AGENT.id, defaultProjectId: null, chatAvailable: true })
  })

  test('maps all RuntimeModes cleanly and distinguishes auto from full-access on retry matching', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const requests = []
    resetMocks({
      api: {
        engine: {
          createAgent: async (body) => {
            requests.push(body)
            return { agentId: body.id, instanceId: 'nabla-' + body.id, enabled: true, refusal: null }
          },
          agents: async () => ({
            agents: [{
              agentId: AGENT.id, baseAgentId: 'claude', model: PLACE.model, name: AGENT.name,
              description: AGENT.description, permissionCeiling: 'full', runtimeModeCeiling: 'auto',
              delegatable: true, enabled: true, refusal: null,
            }],
          }),
        },
        rosterAgent: async () => ({
          id: AGENT.id, agent_class: 'custom',
          engine: { model_id: 'claude-code', submodel: PLACE.model }, harness: {},
        }),
        agentSystemPrompt: async () => ({ text: AGENT.instructions }),
      },
    })
    for (const runtimeMode of ['approval-required', 'auto-accept-edits', 'auto', 'full-access']) {
      await chatBuilder.saveAgent(AGENT, { ...PLACE, runtimeMode })
    }
    assert.deepEqual(
      requests.map((r) => [r.permissionCeiling, r.runtimeModeCeiling ?? null]),
      [['research', null], ['edits', null], ['full', 'auto'], ['full', null]],
    )
    assert.equal(await chatBuilder.matchesAgent(AGENT, { ...PLACE, runtimeMode: 'auto' }), true)
    assert.equal(await chatBuilder.matchesAgent(AGENT, { ...PLACE, runtimeMode: 'full-access' }), false)
  })

  test('uses the session decision route once and refreshes the library and agent after approval', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const written = []
    const m = resetMocks({ api: { engine: { decideCapability: async (decision) => {
      written.push(decision)
      return { status: decision.action === 'accept' ? 'applied' : 'dismissed' }
    } } }, refreshSkills: async (force) => m.calls.push(['refreshSkills', force]) })
    const decision = { action: 'accept', target_agent_id: AGENT.id, selected_ids: ['review'] }
    await chatBuilder.decideCapability({ action: 'dismiss' })
    assert.deepEqual(m.calls, [])
    assert.deepEqual(await chatBuilder.decideCapability(decision), { status: 'applied' })
    assert.deepEqual(written, [{ action: 'dismiss' }, decision])
    assert.deepEqual(m.calls, [['refreshSkills', true], 'refreshEngineAgents', ['refreshRegistry', true]])
  })

  test('confirms registration to the card before refreshing lists and never confirms a rejected write', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const refreshing = Promise.withResolvers()
    const finish = Promise.withResolvers()
    let confirmed = 0
    resetMocks({
      refreshEngineAgents: async () => { refreshing.resolve(); await finish.promise },
    })
    const onRegistered = () => { confirmed++ }
    const pending = chatBuilder.saveAgent(AGENT, PLACE, onRegistered)
    try {
      await refreshing.promise
      assert.equal(confirmed, 1)
    } finally {
      finish.resolve()
      await pending
    }
    resetMocks({ api: { engine: { createAgent: async () => ({ agentId: 'different' }) } } })
    await assert.rejects(() => chatBuilder.saveAgent(AGENT, PLACE, onRegistered), /Couldn't create/)
    assert.equal(confirmed, 1)
  })

  test('awaits both refreshEngineAgents and refreshRegistry(true) before resolving so Agent Hub updates without reload', async () => {
    const { chatBuilder } = await loadChatBuilder()
    let finishEngine = () => {}, finishRegistry = () => {}
    const done = []
    resetMocks({
      refreshEngineAgents: () => new Promise((r) => { finishEngine = () => { done.push('engine'); r() } }),
      refreshRegistry: (force) => new Promise((r) => { assert.equal(force, true); finishRegistry = () => { done.push('registry'); r() } }),
    })
    let settled = false
    const pending = chatBuilder.saveAgent(AGENT, PLACE).then(() => { settled = true })
    await new Promise((r) => setTimeout(r, 15))
    assert.equal(settled, false)
    finishEngine()
    await new Promise((r) => setTimeout(r, 15))
    assert.equal(settled, false)
    finishRegistry()
    await pending
    assert.equal(settled, true)
    assert.deepEqual(done, ['engine', 'registry'])
  })

  test('still resolves and completes the sibling refresh when one Agent Hub refresh fails', async () => {
    const { chatBuilder } = await loadChatBuilder()
    let registryRan = false
    resetMocks({ refreshEngineAgents: async () => { throw new Error('temporary blip') }, refreshRegistry: async (f) => { assert.equal(f, true); registryRan = true } })
    await chatBuilder.saveAgent(AGENT, PLACE)
    assert.equal(registryRan, true)
  })

  test('409 engine duplicate accepts exact base + model match and rejects mismatched base, model, or attachments', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const baseRow = { agentId: AGENT.id, baseAgentId: 'claude', model: PLACE.model, name: AGENT.name, description: AGENT.description, permissionCeiling: 'research', delegatable: true, enabled: true, refusal: null }
    const baseRoster = { id: AGENT.id, agent_class: 'custom', engine: { model_id: 'claude-code', submodel: PLACE.model }, harness: {} }
    const setup409 = (rowPatch = {}, rosterPatch = {}) => resetMocks({
      api: {
        engine: { createAgent: async () => { throw Object.assign(new Error('already exists'), { status: 409 }) }, agents: async () => ({ agents: [{ ...baseRow, ...rowPatch }] }) },
        rosterAgent: async () => ({ ...baseRoster, ...rosterPatch }),
        agentSystemPrompt: async () => ({ text: AGENT.instructions }),
      },
    })
    const m = setup409()
    assert.equal(await chatBuilder.matchesAgent(AGENT, PLACE), true)
    assert.deepEqual(m.calls, [])
    await chatBuilder.saveAgent(AGENT, PLACE)
    assert.deepEqual(m.calls, ['refreshEngineAgents', ['refreshRegistry', true]])

    for (const [label, rowPatch, rosterPatch] of [
      ['different base account', { baseAgentId: 'claude-work' }, {}],
      ['different base driver', { baseAgentId: 'codex' }, {}],
      ['different pinned model', { model: 'claude-opus-5-5' }, { engine: { model_id: 'claude-code', submodel: 'claude-opus-5-5' } }],
      ['default vs pinned model', { model: null }, { engine: { model_id: 'claude-code' } }],
      ['extra saved skill', {}, { harness: { skills: ['extra.md'] } }],
      ['refused agent', { refusal: { code: 'model_unavailable' } }, {}],
    ]) {
      setup409(rowPatch, rosterPatch)
      assert.equal(await chatBuilder.matchesAgent(AGENT, PLACE), false, label)
      await assert.rejects(() => chatBuilder.saveAgent(AGENT, PLACE), /Couldn't create Email Draft Assistant/, label)
    }
  })

  test('a saved tool is written on the tool, not on the agent, so a finished registration is read from both', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const attach = (id) => ({ id: 'studio_tool_' + id, title: id, description: '', icon: 'tool', kind: 'tool', mode: 'attach', selected: true })
    const agent = { ...AGENT, items: [attach('title_case'), attach('longest_cue')] }
    const read = []
    const set = (attached, status = 409) => resetMocks({ api: {
      engine: { createAgent: async (body) => { read.push(body.studioToolIds); throw Object.assign(new Error('already exists'), { status }) },
        agents: async () => ({ agents: [{ agentId: AGENT.id, baseAgentId: 'claude', model: PLACE.model, name: AGENT.name, description: AGENT.description, permissionCeiling: 'research', delegatable: true, enabled: true, refusal: null }] }) },
      // 빌더가 지은 글틀(title_case)은 에이전트에 적히고, 코드 도구(longest_cue)는 그 도구가 에이전트를 적는다
      rosterAgent: async () => ({ id: AGENT.id, agent_class: 'custom', engine: { model_id: 'claude-code', submodel: PLACE.model }, harness: {}, studioToolIds: ['title_case'] }),
      agentSystemPrompt: async () => ({ text: AGENT.instructions }),
      studioTools: { get: async (id) => { read.push(id); return { id, attachedAgentIds: attached } } },
    } })
    set([AGENT.id])
    assert.equal(await chatBuilder.matchesAgent(agent, PLACE), true)
    assert.equal((await chatBuilder.saveAgent(agent, PLACE)).agentId, AGENT.id)
    assert.deepEqual(read, ['longest_cue', ['title_case', 'longest_cue'], 'longest_cue'])
    set(['someone_else'])
    assert.equal(await chatBuilder.matchesAgent(agent, PLACE), false)
    await assert.rejects(() => chatBuilder.saveAgent(agent, PLACE), /Couldn't create/)
  })

  test('checks an interrupted registration without creating a missing agent or treating a failed read as missing', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const apiPlace = { kind: 'api', provider: 'openrouter', base: 'openrouter-api', model: 'vendor/custom-model-v2' }
    const m = resetMocks()
    for (const place of [PLACE, apiPlace]) assert.equal(await chatBuilder.matchesAgent(AGENT, place), false)
    assert.equal(m.calls.some((c) => c === 'createAgent' || c[0] === 'saveRosterAgent'), false)
    resetMocks({ api: { rosterAgent: async () => { throw new Error('Offline') } } })
    for (const place of [PLACE, apiPlace]) await assert.rejects(() => chatBuilder.matchesAgent(AGENT, place), /Offline/)
  })

  test('turns failures into a short plain one-line message without technical jargon', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const cases = [
      [Object.assign(new Error('baseAgent must be an installed agent such as claude'), { status: 400 }), true, ['baseAgent', 'HTTP', '400']],
      [Object.assign(new Error('That id is already used by another agent'), { status: 409 }), true, ['HTTP', '409']],
      [Object.assign(new Error('Session required'), { status: 403, needs: 'session' }), true, ['HTTP', '403']],
      [Object.assign(new Error('Traceback: ECONNREFUSED 127.0.0.1:8000\nline 42'), { status: 500 }), false, ['Traceback', 'ECONNREFUSED', '127.0.0.1', '500', 'line 42']],
      [new TypeError('Failed to fetch'), false, ['TypeError', 'Failed to fetch']],
    ]
    for (const [err, expectCause, forbidden] of cases) {
      resetMocks({ api: { engine: { createAgent: async () => { throw err }, agents: async () => ({ agents: [] }) }, agentSystemPrompt: async () => ({ text: '' }) } })
      await assert.rejects(() => chatBuilder.saveAgent(AGENT, PLACE), (thrown) => {
        assert.ok(thrown instanceof Error && thrown.message.length > 0 && thrown.message.length <= 100 && !/[\r\n]/.test(thrown.message))
        assert.ok(thrown.message.startsWith("Couldn't create Email Draft Assistant"), thrown.message)
        for (const word of forbidden) assert.ok(!thrown.message.includes(word), `jargon "${word}" leaked into "${thrown.message}"`)
        assert.equal(thrown.cause, expectCause ? err.message : undefined)
        return true
      })
    }
  })

  test('appConnections.connect hides technical errors behind a plain one-line message', async () => {
    const { chatBuilder } = await loadChatBuilder()
    resetMocks({ connectApps: { catalog: { current: () => [], subscribe: () => () => {} }, connect: async () => { throw new Error('ECONNRESET socket hang up at bridge.js:88') }, detach: async () => {} } })
    await assert.rejects(() => chatBuilder.apps.connect([{ appId: 'gmail', agentId: AGENT.id }]), (t) => { assert.equal(t.message, "Couldn't connect apps"); return true })
    const ac = new AbortController()
    ac.abort()
    await chatBuilder.apps.connect([{ appId: 'gmail', agentId: AGENT.id }], { signal: ac.signal })
  })

  test('saves API-key provider agents with exact model via roster API and refreshes Agent Hub without reload', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const m = resetMocks()
    const apiPlace = { kind: 'api', provider: 'openrouter', base: 'openrouter-api', model: 'vendor/custom-model-v2' }
    const skill = { name: 'summarize', title: 'Summarize', whenToUse: 'New email' }
    await chatBuilder.saveAgent({ ...AGENT, newSkills: [skill] }, apiPlace)

    const saved = m.calls.find((c) => Array.isArray(c) && c[0] === 'saveRosterAgent')
    assert.ok(saved, 'must call saveRosterAgent, not engine.createAgent')
    assert.equal(m.calls.includes('createAgent'), false)
    assert.equal(saved[1].engine.model_id, 'openrouter-api')
    assert.equal(saved[1].engine.model, 'vendor/custom-model-v2')
    assert.equal(saved[1].engine.submodel, 'vendor/custom-model-v2')
    assert.deepEqual(saved[1].engine.submodels, ['vendor/custom-model-v2'])
    assert.equal(saved[1].studio.instructions, AGENT.instructions)
    assert.equal(saved[1].studio.newSkills[0].when_to_use, skill.whenToUse)
    assert.deepEqual(saved[1].harness.skills, ['summarize.md'])
    assert.equal(m.calls.some((c) => c[0] === 'saveAgentSystemPrompt'), false)
    assert.ok(m.calls.includes('refreshEngineAgents'))
    assert.ok(m.calls.some((c) => Array.isArray(c) && c[0] === 'refreshRegistry' && c[1] === true))
  })

  test('requires an exact API agent on retry and leaves rollback to the atomic registration request', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const apiPlace = { kind: 'api', provider: 'deepseek', base: 'deepseek-api', model: 'deepseek-model-exact' }

    const matchingExisting = { id: AGENT.id, agent_class: 'custom', name: AGENT.name, description: AGENT.description, runtime: 'openai_compat', engine: { model_id: 'deepseek-api', model: 'deepseek-model-exact', submodel: 'deepseek-model-exact' }, auth: { api_key_env: 'DEEPSEEK_API_KEY' }, harness: {} }
    const retryMocks = resetMocks({ api: { rosterAgent: async () => matchingExisting, agentSystemPrompt: async () => ({ text: AGENT.instructions }) } })
    assert.equal(await chatBuilder.matchesAgent(AGENT, apiPlace), true)
    await chatBuilder.saveAgent(AGENT, apiPlace)
    assert.equal(retryMocks.calls.some((c) => ['saveRosterAgent', 'saveAgentSystemPrompt'].includes(c[0])), false)
    resetMocks({ api: { rosterAgent: async () => matchingExisting, agentSystemPrompt: async () => ({ text: '' }) } })
    await assert.rejects(() => chatBuilder.saveAgent(AGENT, apiPlace), /Couldn't create Email Draft Assistant/)

    for (const [label, patch] of [
      ['different submodel', { engine: { model_id: 'deepseek-api', model: 'other-model', submodel: 'other-model' } }],
      ['mismatched engine.model', { engine: { model_id: 'deepseek-api', model: 'other-model', submodel: 'deepseek-model-exact' } }],
      ['different provider row', { engine: { model_id: 'openai-api', model: 'deepseek-model-exact', submodel: 'deepseek-model-exact' } }],
      ['extra skill', { harness: { skills: ['extra.md'] } }],
      ['base agent collision', { agent_class: 'base' }],
    ]) {
      resetMocks({ api: { rosterAgent: async () => ({ ...matchingExisting, ...patch }) } })
      await assert.rejects(() => chatBuilder.saveAgent(AGENT, apiPlace), /Couldn't create Email Draft Assistant/, label)
    }

    const rollbackMocks = resetMocks({ api: { saveRosterAgent: async () => { throw Object.assign(new Error('Prompt rejected'), { status: 400 }) } } })
    await assert.rejects(() => chatBuilder.saveAgent(AGENT, apiPlace), /Couldn't create Email Draft Assistant/)
    assert.equal(rollbackMocks.calls.some((c) => c[0] === 'deleteRosterAgent'), false)
  })
})

describe('chatBuilder.connect', () => {
  const ROW = { id: 'dsh', name: 'DeepSeek', also: ['DeepSeek Harness'], worksIn: 'chat', personOnly: true, agentId: null, connected: false }
  const OFFER = { install: 'npm install -g @deepseek-ai/dsh', guide: 'https://example.com/dsh', note: "Needs Node.js, which isn't installed." }
  const PROGRAM = { id: 'dsh', name: 'DeepSeek', location: 'Windows', distro: null, path: 'C:/tools/dsh.cmd', agent_id: null, enabled: false, works_in: 'chat', agents: [] }

  /** 이 PC 의 판 하나 - 시험이 고치면 다음 읽기가 그것을 싣는다 */
  function computer(first = {}) {
    const pc = { row: ROW, installed: [], available: [{ id: 'dsh', name: 'DeepSeek', works_in: 'chat', install: OFFER.install }], keySaved: false, refusals: [], roster: [],
      instance: { enabled: true, installed: true, auth: 'authenticated', status: 'ready', message: null }, ...first }
    const { calls } = resetMocks({
      api: {
        engine: {
          agents: async () => { calls.push('agents'); return { revision: 'r1', agents: pc.refusals, installed: [], connectable: [pc.row] } },
          // Chat 이 그 에이전트로 스스로 시작해 본 답(GET /api/engine/engines)
          engines: async () => {
            calls.push('engines')
            return { state: 'ready', agents: { 'hub-deepseek': { instanceId: 'dsh-1', refusal: null } },
              engines: [{ instanceId: 'dsh-1', name: 'DeepSeek', enabled: true, useInChat: true, instance: pc.instance }] }
          },
        },
        agentCatalog: async () => { calls.push('catalog'); return { installed: pc.installed, available: pc.available, distros: [], errors: [], logins: {} } },
        agentVersion: async (id) => { calls.push(['version', id]); return { offer: OFFER } },
        agentStatus: async () => ({ installed: true, logged_in: true }),
        apiKeys: async () => ({ keys: [{ env: 'DEEPSEEK_API_KEY', configured: pc.keySaved, masked: '••••••••TEST' }] }),
      },
      refreshRegistry: async () => ({ roster: pc.roster, models: [] }),
    })
    return { pc, calls }
  }
  const reading = async (source) => {
    await source.refresh()
    return source.current()
  }
  const until = async (ready) => { for (let i = 0; i < 50 && !ready(); i += 1) await new Promise((resolve) => setImmediate(resolve)) }

  test('says what is left and what an install runs, and never carries a key', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const { pc, calls } = computer()
    const source = chatBuilder.connect.look('deepseek harness')
    assert.equal(chatBuilder.connect.look('deepseek harness'), source, 'one name has one source')
    const { icon, ...look } = (await reading(source)).data
    assert.deepEqual(look, { id: 'dsh', name: 'DeepSeek', worksIn: 'chat', agentId: null, connected: false, step: 'install', why: null,
      command: OFFER.install, guide: OFFER.guide, note: OFFER.note })
    assert.equal(typeof icon, 'function')
    Object.assign(pc, { installed: [PROGRAM], available: [] })
    calls.length = 0
    const next = (await reading(source)).data
    assert.deepEqual([next.step, next.command, next.guide, next.note], ['key', null, null, null])
    assert.equal(next.icon, icon, 'the logo stays the same part')
    assert.deepEqual(calls, ['agents', 'catalog'], 'only an install needs its command')
    pc.keySaved = true
    const last = (await reading(source)).data
    assert.equal(last.step, 'turn-on')
    assert.doesNotMatch(JSON.stringify([look, next, last]), /TEST|DEEPSEEK_API_KEY/)
  })

  test('calls a provider connected once Chat has started it, and says why one does not work', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const { pc, calls } = computer({ row: { ...ROW, agentId: 'hub-deepseek', connected: true } })
    const source = chatBuilder.connect.look('dsh')
    const said = async () => { const { step, connected, agentId, why } = (await reading(source)).data; return [connected, agentId, step, why] }
    assert.deepEqual(await said(), [true, 'hub-deepseek', null, null])
    assert.deepEqual(calls, ['agents', 'engines'], 'nothing is left to do, so nothing more is read')
    // 서버가 아는 것은 다 갖췄는데 Chat 이 시작하지 못했거나 아직 해 보는 중이다
    const ready = pc.instance
    pc.instance = { ...ready, status: 'warning', message: "DeepSeek didn't start" }
    assert.deepEqual(await said(), [false, 'hub-deepseek', null, "DeepSeek didn't start"])
    pc.instance = { ...ready, status: 'unknown', message: 'Checking' }
    assert.deepEqual(await said(), [false, 'hub-deepseek', null, null])
    // Chat 에서 돌지 않는 것은 서버의 말이 전부다
    calls.length = 0
    pc.row = { ...ROW, agentId: 'hub-deepseek', connected: true, worksIn: 'teams' }
    assert.deepEqual(await said(), [true, 'hub-deepseek', null, null])
    assert.deepEqual(calls, ['agents'])
    // 등록되고 켜져 있어 창에 할 일이 없는데 Chat 이 거절한다
    Object.assign(pc, { row: { ...ROW, agentId: 'hub-deepseek' }, installed: [{ ...PROGRAM, agent_id: 'hub-deepseek', enabled: true }], available: [],
      roster: [{ id: 'hub-deepseek', harness_id: 'dsh', enabled: true }], refusals: [{ agentId: 'hub-deepseek', refusal: { code: 'cannot_start', message: 'Update Node.js to use DeepSeek' } }] })
    const refused = (await reading(source)).data
    assert.deepEqual([refused.step, refused.why], [null, 'Update Node.js to use DeepSeek'])
    const other = chatBuilder.connect.look('딥시크')
    assert.deepEqual([(await reading(other)).phase, other.current().data], ['failed', null])
  })

  test('opens the window on what the card showed, and reads again before it shows the next step', async () => {
    const { chatBuilder, openProvider } = await loadChatBuilder()
    const { pc, calls } = computer()
    const source = chatBuilder.connect.look('dsh')
    const shown = (await reading(source)).data
    assert.equal(shown.command, 'npm install -g @deepseek-ai/dsh')
    const closed = chatBuilder.connect.run('dsh', shown.command)
    assert.deepEqual(openProvider.current().provider, shown)
    Object.assign(pc, { installed: [PROGRAM], available: [] })
    openProvider.current().done()
    assert.equal(await closed, null)
    assert.equal(openProvider.current(), null)
    assert.equal(source.current().data.step, 'key', 'the card is right the moment the window is gone')

    calls.length = 0
    const done = chatBuilder.connect.run('dsh')
    pc.row = { ...ROW, agentId: 'hub-deepseek', connected: true }
    openProvider.current().done('hub-deepseek')
    assert.equal(await done, 'hub-deepseek')
    assert.ok(calls.includes('refreshEngineAgents'), 'the lists of agents follow')

    // 다른 카드를 누르면 앞의 창은 답 없이 닫힌다
    const first = chatBuilder.connect.run('dsh')
    const second = chatBuilder.connect.run('dsh')
    assert.equal(await first, null)
    openProvider.current().done()
    assert.equal(await second, null)
  })

  test('a card that has not read the provider yet opens the same window, and gets its place once it is connected', async () => {
    const { chatBuilder, openProvider } = await loadChatBuilder()
    const { pc } = computer()
    const MODEL = { id: 'dsh-acp', cli_model: 'agent-default', submodels: ['agent-default', 'deepseek-official/deepseek-flash'] }
    globalThis.__chatBuilderMocks.refreshRegistry = async () => ({ roster: pc.roster, models: [MODEL] })
    const place = () => chatBuilder.bases.current().data.map(({ id, ready, connect, personOnly, models }) => [id, ready, connect, personOnly, models.length])
    await reading(chatBuilder.bases)
    assert.deepEqual(place(), [['dsh', false, 'dsh', true, 1]], 'a provider that can be connected has a place before it is connected')
    const answer = chatBuilder.connect.run('DeepSeek')          // 아무 카드도 읽지 않은 이름이다
    await until(() => openProvider.current())
    const { name, step, command } = openProvider.current().provider
    assert.deepEqual([name, step, command], ['DeepSeek', 'install', null], 'no card showed the command, so the window waits with it')
    Object.assign(pc, { row: { ...ROW, agentId: 'deepseek', connected: true }, roster: [{ id: 'deepseek', name: 'DeepSeek', runtime: 'cli', harness_id: 'dsh', enabled: true, engine: { model_id: 'dsh-acp' } }] })
    openProvider.current().done('deepseek')
    assert.equal(await answer, 'deepseek')
    await until(() => place()[0][1])
    assert.deepEqual(place(), [['deepseek', true, 'dsh', true, 1]], 'the same card can go on')
    // 읽을 수 없으면 창 없이 말한다 - 카드가 Agent Hub 로 이끈다
    await assert.rejects(() => chatBuilder.connect.run('딥시크'), /Couldn't read 딥시크/)
    assert.equal(openProvider.current(), null)
  })
})

describe('chatBuilder.swarm', () => {
  const run = (over) => ({ run: { run_id: 'r1', goal: 'Type the API', state: 'running', status: null, error: null, resets_at: null, can_resume: false,
    swarm: { phase: 'working', paused: false, counts: { total: 4, done: 1 }, goal: [{ text: 'Typed', state: 'unchecked' }] }, ...over } })
  const failed = (status, message, code) => Object.assign(new Error(message), { status, code })
  const ORDER = { title: 'Typed API', goal: 'Type the API', doneWhen: ['Typed'], agents: ['claude'], access: 'read' }
  /** 도는 읽기가 끝날 때까지 */
  const settle = async () => { for (let i = 0; i < 20; i += 1) await new Promise((resolve) => setImmediate(resolve)) }

  test('follows a running swarm while its card is seen, through a dropped read, and rests once it ended', async (t) => {
    const { chatBuilder } = await loadChatBuilder()
    const answers = []
    const { calls } = resetMocks({ api: { engine: { swarm: async (...card) => {
      calls.push(card.join('/'))
      const next = answers.shift()
      if (next instanceof Error) throw next
      return next
    } } } })
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const source = chatBuilder.swarm.look({ thread: 't1', item: 'i1' })
    assert.equal(chatBuilder.swarm.look({ thread: 't1', item: 'i1' }), source, 'one card has one source')
    assert.notEqual(chatBuilder.swarm.look({ thread: 't1', item: 'i2' }), source)
    const step = async (answer) => { answers.push(answer); t.mock.timers.tick(2_000); await settle() }
    answers.push(run())
    const off = source.subscribe(() => {})
    await settle()
    assert.deepEqual(source.current().data.run, { id: 'r1', goal: 'Type the API', status: 'running', phase: 'working', paused: false, held: null, done: 1, total: 4,
      points: [{ text: 'Typed', state: 'unchecked', why: null }], error: null, resetsAt: null, canResume: false, test: null })
    await step(failed(502, 'Bad gateway'))
    assert.equal(source.current().phase, 'ready')
    assert.equal(source.current().data.run.done, 1, 'a dropped read keeps what was there')
    await step(run({ swarm: { phase: 'waiting', held_by: 'memory', now: 'this computer has no free memory · starts by itself when there is room' } }))
    assert.deepEqual([source.current().data.run.phase, source.current().data.run.held], ['waiting', 'memory'])
    globalThis.__chatBuilderMocks.chatShown = false
    await step(run({ swarm: null }))
    assert.equal(calls.length, 4)
    await step(run())
    assert.equal(calls.length, 4, 'a chat nobody sees is not read again')
    answers.length = 0
    globalThis.__chatBuilderMocks.chatShown = true
    answers.push(run({ state: 'done', status: 'usage_limited', error: 'Weekly limit', resets_at: '2026-12-24T01:00:00Z', can_resume: true }))
    source.retry()
    await settle()
    const { status, error, resetsAt, canResume } = source.current().data.run
    assert.deepEqual([status, error, resetsAt, canResume], ['usage_limited', 'Weekly limit', '2026-12-24T01:00:00Z', true])
    t.mock.timers.tick(60_000)
    await settle()
    assert.equal(calls.length, 5, 'nothing is read after the end')
    off()
  })

  test('starts, stops and resumes the swarm of its card and says why it can not', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const card = { thread: 't2', item: 'i1' }
    let starting = async () => run()
    let resuming = async () => ({ run_id: 'r2' })
    const { calls } = resetMocks({ api: {
      engine: { swarm: async () => run({ can_resume: true }), startSwarm: async (body) => { calls.push(body); return starting() } },
      stopRun: async (id) => { calls.push(['stop', id]) },
      resumeRun: async (id) => { calls.push(['resume', id]); return resuming() },
    } })
    const { swarm } = chatBuilder
    assert.equal(await swarm.start(card, { ...ORDER, pieces: ['a', 'b'], specialists: [{ name: 'Typist', pieces: ['c'] }], tools: ['type_check'], checkPieces: true }), 'r1')
    assert.deepEqual(calls.pop(), { thread: 't2', item: 'i1', goal: 'Type the API', permission: 'research',
      swarm: { title: 'Typed API', agents: ['claude'], items: ['a', 'b', { task: 'c', worker: 'Typist' }], experts: [{ name: 'Typist' }], tools: ['type_check'], done: ['Typed'], check: 'peer' } })
    assert.equal(swarm.look(card).current().data.run.id, 'r1', 'the card knows its run before the answer goes out')
    await swarm.start(card, { ...ORDER, chosen: [{ agent: 'claude', effort: 'low' }], atOnce: 10 })
    assert.deepEqual([calls.at(-1).swarm.chosen, calls.pop().swarm.max_workers], [[{ agent: 'claude', effort: 'low' }], 10])
    await swarm.start(card, { ...ORDER, doneWhen: [], access: 'full' })
    assert.deepEqual(calls.pop(), { thread: 't2', item: 'i1', goal: 'Type the API', permission: 'full', swarm: { title: 'Typed API', agents: ['claude'] } })

    await swarm.stop(card)
    assert.equal(await swarm.resume(card), 'r2')
    assert.deepEqual(calls.splice(0), [['stop', 'r1'], ['resume', 'r1']])

    const waits = async () => { throw failed(202, 'This uses a paid API.', 'needs_cost_approval') }
    starting = waits
    resuming = waits
    assert.equal(await swarm.start(card, ORDER), null)
    assert.equal(await swarm.resume(card), null)
    starting = async () => { throw failed(400, "There is no agent called 'claude'") }
    await assert.rejects(swarm.start(card, ORDER), (error) => {
      assert.match(error.message, /^Couldn't start the swarm/)
      assert.equal(error.cause, "There is no agent called 'claude'")
      return true
    })
    // 지나가는 문제는 계획을 고칠 일이 아니다
    for (const problem of [failed(409, 'Another run is using this folder'), failed(429, 'Too many runs'), failed(500, 'boom')]) {
      starting = async () => { throw problem }
      await assert.rejects(swarm.start(card, ORDER), (error) => error.cause === undefined && error.message.startsWith("Couldn't start the swarm"))
    }
  })

  test('shows who would work on what and measures everyone only once for a few presses', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const row = (id, over) => ({ id, name: id, model: `${id}:m1`, remaining: 60, metered: false, usable: true, why: null, held: null, default: true, ...over })
    let suggest = async ({ agents }) => ({ agents: agents.length ? agents : ['a', 'b'], coordinator: 'a', can_start: 5, experts: [], tools: ['Type check'], programs: ['KiCad'], missing: [],
      models: { workers: [{ agent: 'a', model: 'm2', effort: 'high', good_enough: true, why: ['Best here'] }, { agent: 'b', model: 'm1', effort: 'low', good_enough: false, why: [] }] } })
    const { calls } = resetMocks({ api: {
      swarmWorkers: async () => { calls.push('workers'); return { defaults: { max_workers: null }, workers: [row('a'), row('b', { remaining: null }), row('paid', { metered: true, default: false, held: 'Pay per use' }), row('gone', { usable: false, why: 'Not signed in' })] } },
      swarmSuggest: async (body) => { calls.push(body); return suggest(body) },
    }, refreshRegistry: async () => ({ roster: [], models: [] }) })
    const read = async (ask) => {
      const source = chatBuilder.swarm.crew(ask)
      source.subscribe(() => {})()
      await settle()
      return source.current()
    }
    const { data: all } = await read({ goal: 'Type it', agents: null })
    assert.deepEqual(all.agents.map((a) => [a.id, a.model, a.effort, a.left, a.joins, a.easier, a.why]), [
      ['a', 'm2', 'high', 60, true, false, ['Best here']], ['b', 'm1', 'low', null, true, true, []], ['paid', 'm1', null, 60, false, false, ['Pay per use']]])
    assert.deepEqual([all.away, all.joined, all.lead, all.atOnce, all.problem], [[{ id: 'gone', name: 'gone', reason: 'Not signed in' }], ['a', 'b'], 'a', 5, null])
    assert.deepEqual([all.tools, all.asks], [['Type check', 'KiCad'], []])
    const { data: one } = await read({ goal: 'Type it', agents: ['a'], tools: ['type_check'] })
    assert.deepEqual(one.joined, ['a'])
    assert.deepEqual(calls.splice(0), ['workers', { task: 'Type it', agents: [] }, { task: 'Type it', agents: ['a'], tools: ['type_check'] }])

    suggest = async () => { throw failed(400, 'None of these agents can work right now') }
    const { data: refused } = await read({ goal: 'Type it', agents: ['paid'] })
    assert.deepEqual([refused.problem, refused.joined, refused.agents.length, refused.atOnce], ['None of these agents can work right now', ['paid'], 3, null])
    suggest = async () => { throw failed(500, 'boom') }
    assert.equal((await read({ goal: 'Type it', agents: ['b'] })).phase, 'failed')
  })

  test('asks once how each account is paid for, keeps the answer, and looks at everyone again', async (t) => {
    const { chatBuilder } = await loadChatBuilder()
    t.mock.timers.enable({ apis: ['Date'], now: Date.now() + 30_000 })
    const row = (id, over) => ({ id, name: id, model: `${id}:m1`, remaining: null, metered: false, usable: true, why: null, held: null, ask: null, default: true, ...over })
    const unknown = { usable: false, why: 'Nabla does not know how it is billed', ask: 'opencode', default: false }
    const rare = row('devin', { ...unknown, ask: 'devin', name: 'Devin', held: 'Picked only when you name this model' })
    let workers = [row('codex'), row('opencode', { ...unknown, name: 'OpenCode' }), row('reviewer', unknown), rare]
    const { calls } = resetMocks({ api: {
      swarmWorkers: async () => { calls.push('workers'); return { defaults: { max_workers: null }, workers } },
      swarmSuggest: async ({ agents }) => ({ agents: agents.length ? agents : ['codex'], coordinator: 'codex', can_start: 2, experts: [], tools: [], programs: [], missing: [], models: null }),
      declareBilling: async (...said) => { calls.push(said) },
    }, refreshRegistry: async () => ({ roster: [], models: [] }) })
    const read = async (goal, agents = null) => {
      const source = chatBuilder.swarm.crew({ goal, agents })
      source.subscribe(() => {})()
      await settle()
      return source.current().data
    }
    const first = await read('Port it')
    assert.deepEqual(first.asks, [{ id: 'opencode', name: 'OpenCode' }], 'an agent that never joins by itself is not worth a question')
    assert.deepEqual(first.away.map((one) => one.id), ['reviewer', 'devin'], 'the account that is asked about is not also listed as away')
    assert.deepEqual((await read('Port it', ['codex', 'devin'])).asks.map((one) => one.id), ['opencode', 'devin'], 'unless the person named it')
    workers = [row('codex'), row('opencode'), row('reviewer')]
    await chatBuilder.swarm.bill('opencode', 'subscription')
    assert.deepEqual((await read('Port it now')).agents.map((one) => one.id), ['codex', 'opencode', 'reviewer'])
    assert.deepEqual(calls.splice(0), ['workers', ['opencode', 'subscription'], 'workers'])
  })

  test('says why nothing can start in an edition that cannot run a swarm', async (t) => {
    const { chatBuilder } = await loadChatBuilder()
    t.mock.timers.enable({ apis: ['Date'], now: Date.now() + 60_000 })          // 앞 시험이 읽어 둔 에이전트들은 이미 묵었다
    const absent = async () => { throw failed(404, 'This edition of Nabla cannot run a swarm') }
    resetMocks({ api: { swarmWorkers: absent, swarmSuggest: absent }, refreshRegistry: async () => ({ roster: [], models: [] }) })
    const source = chatBuilder.swarm.crew({ goal: 'Type it', agents: null })
    source.subscribe(() => {})()
    await settle()
    const { data } = source.current()
    assert.deepEqual([data.problem, data.agents, data.away, data.atOnce], ['This edition of Nabla cannot run a swarm', [], [], null])
  })

  test('offers the models of each agent, takes the ones the person chose, and keeps them on the card when they are refused', async (t) => {
    const { chatBuilder } = await loadChatBuilder()
    t.mock.timers.enable({ apis: ['Date'], now: Date.now() + 90_000 })
    const row = (id, over) => ({ id, name: id, model: `${id}:m1`, remaining: 60, metered: false, usable: true, why: null, held: null, coordinator: true, default: true, ...over })
    const models = [{ id: 'a', name: 'A', submodels: ['m1', 'm2', 'old'], submodel_labels: { m1: 'One', m2: 'Two' }, submodel_efforts: { m1: ['low', 'high', 'auto'], m2: [] },
      retire_after: { old: '2026-01-01' }, dynamic_workflow: { effort: 'auto' } }]
    let suggest = async () => ({ agents: ['a'], coordinator: 'a', can_start: 5, experts: [], models: { workers: [{ agent: 'a', model: 'm2', effort: null, good_enough: true, why: [] }],
      coordinator: { agent: 'a', model: 'm1', effort: 'high', good_enough: true, why: ['It leads'] } } })
    const { calls } = resetMocks({ api: {
      swarmWorkers: async () => ({ defaults: { max_workers: null }, workers: [row('a'), row('pty', { coordinator: false }), row('late', { default: false })] }),
      swarmSuggest: async (body) => { calls.push(body); return suggest(body) },
    }, refreshRegistry: async () => ({ roster: [], models }) })
    const read = async (ask) => {
      const source = chatBuilder.swarm.crew({ goal: 'Type it', agents: null, ...ask })
      source.subscribe(() => {})()
      await settle()
      return source.current().data
    }
    const chosen = [{ agent: 'a', model: 'Two' }]
    const { agents: [mine, pty], leadsOn } = await read({ chosen })
    assert.deepEqual(calls.splice(0), [{ task: 'Type it', agents: [], chosen }])
    assert.deepEqual([mine.model, mine.modelId, mine.models], ['Two', 'm2', [{ id: 'm1', name: 'One', efforts: ['low', 'high'] }, { id: 'm2', name: 'Two', efforts: [] }]])
    assert.deepEqual([pty.modelId, pty.models], ['m1', []], 'a swarm can not choose what a terminal runs on')
    assert.deepEqual(leadsOn, { model: 'One', effort: 'high', why: ['It leads'] })
    suggest = async () => { throw failed(400, "a has no model called 'Six'") }
    const refused = await read({ chosen: [{ agent: 'late', model: 'Six' }, { agent: 'nobody', model: 'Six' }] })
    assert.deepEqual([refused.problem, refused.joined, refused.leadsOn], ["a has no model called 'Six'", ['a', 'pty', 'late'], null])
  })
})

describe('chatBuilder.test', () => {
  const failed = (status, message, code) => Object.assign(new Error(message), { status, code })
  const settle = async () => { for (let i = 0; i < 20; i += 1) await new Promise((resolve) => setImmediate(resolve)) }
  const ASK = { agent: 'integrator', name: 'Integrals', evalId: 'integrals', access: 'read', stakes: 'critical', compare: [{ plain: true }, { agent: 'codex', effort: 'high' }],
    tasks: [{ id: 'beta', task: 'Integrate.', answer: ['1/60'], source: 'DLMF' }, { id: 'area', task: 'Area?', number: { equals: 2.5, within: 0.1 } },
      { id: 'code', task: 'Write it.', tool: { id: 'runs', answerAs: 'code', given: { n: 3 }, expect: true } }, { id: 'why', task: 'Why?', points: ['Names the bound'] }] }
  const setup = (over) => ({ kind: 'own', agent: 'integrator', title: 'Its own setup', harness: 'Claude', entry: 'claude-code', model: 'claude-opus-5-5', effort: 'high', remaining: 62, metered: false,
    good_enough: null, why: [], left_out: [], differs: [], picked: true, blocked: null, ...over })
  const codex = { kind: 'other', agent: 'codex', harness: 'Codex', entry: 'codex', model: 'gpt-6.3-astra', differs: ['harness', 'model'] }
  const PLAN = { eval: { id: 'integrals', name: 'Integrals', version: 0 }, agent: { id: 'integrator', name: 'Integrator' }, problems: [], left: ['Gemini has no model called x'], repeat: 1, most: { calls: 500 },
    tasks: [{ id: 'beta', task: 'Integrate.', kind: 'text', expected: '1/60', source: 'DLMF' }, { id: 'why', task: 'Why?', kind: 'points', expected: 'Names the bound', source: '' }],
    setups: [setup(), setup({ ...codex, good_enough: false, left_out: ['hooks'], picked: false, blocked: 'Sign in first' })], judge: { harness: 'Codex', entry: 'codex', model: 'gpt-6.3-astra' } }
  const models = [{ id: 'codex', name: 'Codex', submodels: ['gpt-6.3-astra'], submodel_labels: { 'gpt-6.3-astra': 'GPT-6.3 Astra' } },
    { id: 'claude-code', name: 'Claude Code', submodels: ['claude-opus-5-5'], submodel_labels: { 'claude-opus-5-5': 'Claude Opus 5.5' } }]

  test('asks for the plan in the words of Nabla and says why it can not run', async () => {
    const { chatBuilder } = await loadChatBuilder()
    let plan = async () => PLAN
    const { calls } = resetMocks({ api: { planEval: async (body) => { calls.push(body); return plan(body) } }, refreshRegistry: async () => ({ roster: [], models }) })
    const read = async (ask) => {
      const source = chatBuilder.test.plan(ask)
      assert.equal(chatBuilder.test.plan({ ...ask }), source, 'the same question has one answer')
      source.subscribe(() => {})()
      await settle()
      return source.current()
    }
    const { data } = await read(ASK)
    const [body] = calls.splice(0)
    assert.deepEqual(JSON.parse(JSON.stringify(body)), { agent: 'integrator', permission: 'research', stakes: 'critical', compare: [{ kind: 'plain' }, { kind: 'other', agent: 'codex', effort: 'high' }],
      definition: { schema_version: 1, id: 'integrals', display_name: 'Integrals', description: 'Integrals', kind: 'tasks', applies_to: 'node_output', version: 0, tasks: [
        { id: 'beta', task: 'Integrate.', source: 'DLMF', check: { kind: 'text', equals: ['1/60'] } }, { id: 'area', task: 'Area?', check: { kind: 'number', equals: 2.5, within: 0.1 } },
        { id: 'code', task: 'Write it.', check: { kind: 'tool', tool: 'runs', answer_as: 'code', given: { n: 3 }, expect: true } }, { id: 'why', task: 'Why?', check: { kind: 'points', points: ['Names the bound'] } }] } })
    assert.deepEqual([data.name, data.agent, data.checker, data.most, data.refused, data.problem], ['Integrals', 'Integrator', 'Codex · GPT-6.3 Astra', 500, ['Gemini has no model called x'], null])
    assert.deepEqual(data.tasks.map((task) => [task.id, task.expected, task.judged, task.source]), [['beta', '1/60', false, 'DLMF'], ['why', 'Names the bound', true, '']])
    assert.deepEqual(data.setups.map((row) => [row.kind, row.model, row.picked, row.blocked, row.left, row.behind, row.without]),
      [['own', 'Claude Opus 5.5', true, null, 62, false, []], ['other', 'GPT-6.3 Astra', false, 'Sign in first', 62, true, ['hooks']]])

    // 저장된 평가는 id 만, 고친 평가는 읽은 판과 함께 - 말하지 않은 설명은 저장된 그대로다
    await read({ agent: 'claude', name: 'Integrals', evalId: 'integrals', access: 'edits', repeat: 3 })
    assert.deepEqual(calls.splice(0), [{ agent: 'claude', permission: 'edits', eval: 'integrals', repeat: 3 }])
    await read({ agent: 'claude', name: 'Integrals', evalId: 'integrals', access: 'read', baseVersion: 2, tasks: ASK.tasks.slice(0, 1) })
    const [{ definition }] = calls.splice(0)
    assert.deepEqual([definition.version, 'description' in definition], [2, false])

    plan = async () => ({ ...PLAN, setups: [], problems: ["Task 'beta': write the expected answer", "Task 'why': keep it to 8 points"] })
    assert.equal((await read({ ...ASK, repeat: 2 })).data.problem, "Task 'beta': write the expected answer\nTask 'why': keep it to 8 points")
    for (const status of [400, 404]) {
      plan = async () => { throw failed(status, 'Eval not found') }
      const { data: refused } = await read({ ...ASK, repeat: 3, name: `Try ${status}` })
      assert.deepEqual([refused.name, refused.agent, refused.setups, refused.problem], [`Try ${status}`, null, [], 'Eval not found'])
    }
    plan = async () => { throw failed(500, 'boom') }
    assert.equal((await read({ ...ASK, repeat: 4 })).phase, 'failed')
  })

  test('starts what the person ticked and draws the score as it comes', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const card = { thread: 't3', item: 'i1' }
    const line = (key, right, graded, open) => ({ key, right, graded, unsure: 0, lost: 0, open, asked: 12 })
    const exam = { id: 'evr_1', use: null, used: null, eval: { name: 'Integrals' }, tasks: PLAN.tasks, setups: [{ ...setup(), key: 's1' }, { ...setup(codex), key: 's2' }],
      rows: [{ case: 'why', setup: 's2', state: 'wrong', got: 'It just does', reason: 'No bound' }, { case: 'beta', setup: 's1', state: 'right', got: '1/60', reason: null }, { case: 'why', setup: 's1', state: 'running' }],
      result: { setups: [line('s1', 1, 1, 11), line('s2', 3, 4, 8)], pick: null, notes: [] } }
    const page = (over, test) => ({ run: { run_id: 'r1', goal: '', state: 'running', status: null, error: null, resets_at: null, can_resume: false, swarm: { phase: 'working', counts: { total: 40, done: 2 } }, test: { ...exam, ...test }, ...over } })
    let seen = page()
    let starting = async () => page()
    const { calls } = resetMocks({ api: { engine: { swarm: async () => seen, startTest: async (body) => { calls.push(body); return starting() } } }, refreshRegistry: async () => ({ roster: [], models }) })
    const own = JSON.stringify(['own', 'integrator', 'claude-opus-5-5', 'high'])
    const other = JSON.stringify(['other', 'codex', 'gpt-6.3-astra', 'high'])
    const { compare: _compare, tasks: _tasks, ...saved } = ASK
    assert.equal(await chatBuilder.test.start(card, { ...saved, access: 'full', setups: [own, other] }), 'r1')
    assert.deepEqual(calls.splice(0), [{ thread: 't3', item: 'i1', agent: 'integrator', permission: 'full', eval: 'integrals', stakes: 'critical',
      compare: [{ kind: 'own' }, { kind: 'other', agent: 'codex', model: 'gpt-6.3-astra', effort: 'high' }] }])
    const look = () => chatBuilder.swarm.look(card).current().data.run
    assert.deepEqual([look().done, look().total], [5, 24], 'it counts answers, not the pieces behind them')
    assert.deepEqual(look().test.setups.map((row) => [row.id, row.right, row.graded]), [[own, 1, 1], [other, 3, 4]])
    assert.deepEqual([look().test.pick, look().test.notes, look().test.missed], [null, [], [{ task: 'why', setup: other, state: 'wrong', answer: 'It just does', reason: 'No bound' }]])

    seen = page({ state: 'done', status: 'completed' }, { result: { setups: [line('s1', 6, 11, 0), line('s2', 12, 12, 0)], pick: { key: 's2', keep: false, because: 'better', why: [] },
      notes: [{ kind: 'all_wrong', tasks: ['why'] }, { kind: 'lost', key: 's1', count: 1 }, { kind: 'lost', key: 's2', count: 2 }, { kind: 'too_easy' }] } })
    await chatBuilder.swarm.look(card).refresh()
    assert.deepEqual(look().test.pick, { setup: other, because: 'better', tasks: null })
    assert.deepEqual(look().test.notes, [{ kind: 'all_wrong', count: 1 }, { kind: 'lost', count: 3 }, { kind: 'too_easy', count: 0 }])
    assert.deepEqual([look().test.id, look().test.use, look().test.used], ['evr_1', null, null])

    // 고친 평가가 그새 바뀌었으면 에이전트가 다시 읽어야 한다. 지나가는 문제는 아니다
    for (const [problem, cause] of [[failed(409, 'This eval changed'), 'This eval changed'], [failed(500, 'boom'), undefined]]) {
      starting = async () => { throw problem }
      await assert.rejects(chatBuilder.test.start(card, { ...saved, setups: [own] }), (error) => error.cause === cause && error.message.startsWith("Couldn't start the test"))
    }
  })

  test('sets the agent up as the test recommends and shows it on the card and in Agent Hub', async () => {
    const { chatBuilder } = await loadChatBuilder()
    const card = { thread: 't4', item: 'i1' }
    const line = (key, right) => ({ key, right, graded: 12, unsure: 0, lost: 0, open: 0, asked: 12 })
    const test = { id: 'evr_1', use: { setup: 's2', how: 'copy' }, used: null, eval: { name: 'Integrals' }, tasks: PLAN.tasks, setups: [{ ...setup(), key: 's1' }, { ...setup(codex), key: 's2' }], rows: [],
      result: { setups: [line('s1', 6), line('s2', 12)], pick: { key: 's2', keep: false, because: 'better', why: [] }, notes: [] } }
    let applying = async () => { Object.assign(test, { use: null, used: { setup: 's2', how: 'copy', agent: 'integrator-codex', name: 'Integrator (Codex)', left_out: ['hooks'], at: '2026-12-24T00:00:00Z' } }) }
    const { calls } = resetMocks({
      api: { engine: { swarm: async () => ({ run: { run_id: 'r1', goal: '', state: 'done', status: 'completed', error: null, resets_at: null, can_resume: false, swarm: {}, test } }) },
        applyEvalRun: async (id) => { calls.push(id); await applying() } },
      refreshRegistry: async (force) => { if (force) calls.push('agents'); return { roster: [], models } }, refreshEngineAgents: async () => calls.push('chat agents') })
    const other = JSON.stringify(['other', 'codex', 'gpt-6.3-astra', 'high'])
    const look = () => chatBuilder.swarm.look(card).current().data.run.test
    await chatBuilder.swarm.look(card).refresh()
    assert.deepEqual([look().use, look().used], [{ setup: other, how: 'copy' }, null])
    await chatBuilder.test.apply(card, 'evr_1')
    assert.deepEqual([...calls.splice(0)].sort(), ['agents', 'chat agents', 'evr_1'])
    assert.deepEqual([look().use, look().used], [null, { setup: other, how: 'copy', agent: 'integrator-codex', name: 'Integrator (Codex)', without: ['hooks'] }])
    applying = async () => { throw failed(409, 'Codex is turned off') }
    await assert.rejects(chatBuilder.test.apply(card, 'evr_1'), (error) => error.message.startsWith("Couldn't set the agent up"))
  })
})

describe('Connect -> Studio agent handoff', async () => {
  const handoff = await import('../../src/features/agent-hub/connect/studioAgentHandoff.js')
  const { createStudioAgentBuilderOpener, validateStudioAgentDraft } = await import('../../src/features/chat/studioAgentOpener.js')
  const { openRequestAction } = await import('../../src/features/engine-chat/engineChat.js')
  const SYNTHETIC_KEY = 'sk-synthetic-test-only-0000'

  test('forwards prefilled provider + model for all supported API providers without ever leaking secrets', async () => {
    const opened = []
    const unregister = handoff.registerStudioAgentBuilder(createStudioAgentBuilderOpener({ openBuildFlow: (draft) => { opened.push(draft); return true } }))
    try {
      assert.equal(handoff.isStudioAgentBuilderAvailable(), true)
      for (const [provider, expectedProvider, model] of [
        ['deepseek', 'deepseek', 'deepseek-model-1'], ['openrouter', 'openrouter', 'vendor/model-x'],
        ['xai', 'xai', 'grok-model-1'], ['grok', 'xai', 'grok-model-2'], ['anthropic', 'anthropic', 'claude-model-1'],
        ['openai', 'openai', 'openai-model-1'], ['google', 'google', 'gemini-model-1'], ['sakana', 'sakana', 'sakana-model-1'],
      ]) {
        const res = await handoff.handOffToStudioAgentBuilder({ provider, providerLabel: provider.toUpperCase(), model, apiKey: SYNTHETIC_KEY, token: SYNTHETIC_KEY, secret: SYNTHETIC_KEY })
        assert.equal(res.ok, true, `expected ${provider} to open`)
        const last = opened.at(-1)
        assert.equal(last.provider, expectedProvider)
        assert.equal(last.model, model)
        assert.equal(JSON.stringify(last).includes(SYNTHETIC_KEY), false)
        assert.deepEqual(Object.keys(last).sort(), ['model', 'provider', 'providerLabel'])
      }
    } finally { unregister() }
    assert.equal(handoff.isStudioAgentBuilderAvailable(), false)
  })

  test('blocks unsupported providers with a short plain notice and never calls openBuildFlow', async () => {
    const opened = []
    const unregister = handoff.registerStudioAgentBuilder(createStudioAgentBuilderOpener({ openBuildFlow: (draft) => { opened.push(draft); return true } }))
    try {
      for (const [provider, providerLabel, reason] of [
        ['moonshot', 'Moonshot', 'provider_not_runnable'], ['kimi', 'Kimi', 'provider_not_runnable'],
        ['custom', 'Custom endpoint', 'custom_provider_needs_setup'], ['unknown_vendor', 'Mystery', 'unsupported_provider'],
      ]) {
        const res = await handoff.handOffToStudioAgentBuilder({ provider, providerLabel, model: 'some-model', apiKey: SYNTHETIC_KEY })
        assert.equal(res.ok, false)
        assert.equal(res.reason, reason)
        assert.ok(res.title.length > 0 && res.title.length <= 80 && !JSON.stringify(res).includes(SYNTHETIC_KEY))
        assert.doesNotMatch(`${res.title} ${res.detail}`, /\b(HTTP|400|404|500|API_KEY|base_url|openai_compat)\b/)
      }
      assert.equal(opened.length, 0)
    } finally { unregister() }
  })

  test('blocks when member, Chat unavailable, Settings cancelled, or unsupported/discontinued model', async () => {
    const models = [
      { id: 'deepseek-api', interface: 'api', provider: 'deepseek', submodels: ['deepseek-v4-pro'], retire_after: { 'deepseek-chat': '2026-07-24' } },
      { id: 'sakana-api', interface: 'api', provider: 'sakana', model_disabled: true, submodels: ['fugu'] },
      { id: 'claude-code', interface: 'cli', provider: 'anthropic', submodels: ['claude-sonnet-5-5'] },
    ]
    assert.equal((await createStudioAgentBuilderOpener({ isMember: () => true, openBuildFlow: () => true })({ provider: 'deepseek', model: 'deepseek-v4-pro' })).reason, 'unavailable')
    assert.equal((await createStudioAgentBuilderOpener({ isChatUnavailable: () => true, openBuildFlow: () => true })({ provider: 'deepseek', model: 'deepseek-v4-pro' })).reason, 'chat_unavailable')
    assert.equal((await createStudioAgentBuilderOpener({ openBuildFlow: () => false })({ provider: 'deepseek', model: 'deepseek-v4-pro' })).reason, 'cancelled')
    const catalogOpener = createStudioAgentBuilderOpener({ getModels: () => models, openBuildFlow: () => ({ ok: true }) })
    for (const [provider, model] of [
      ['deepseek', 'deepseek-chat'], ['sakana', 'fugu'], ['deepseek', 'claude-sonnet-5-5'],
      ['deepseek', 'openai/gpt-6-luna'], ['deepseek', 'bad model'], ['claude', 'sonnet'],
    ]) {
      assert.equal((await catalogOpener({ provider, model })).reason, 'unsupported_model', `${provider}:${model}`)
    }
    assert.equal((await catalogOpener({ provider: 'deepseek', model: 'deepseek-v4-pro' })).ok, true)
    assert.equal(validateStudioAgentDraft({ provider: 'deepseek', model: 'bad\nline' }).ok, false)
  })

  test('reconciled studioAgentHandoff contract: subscribers, justSaved, mismatch guard, and draft completion wait', async (t) => {
    const { cancelActiveBuildRequest, openRequestSignal, requestOpenAgent, requestOpenBuildAgent, settleOpenRequest, takeOpenRequest } = await import('../../src/features/engine-chat/openRequest.js')
    let changes = 0
    const unsub = handoff.subscribeStudioAgentBuilder(() => { changes += 1 })
    let pendingReq = null
    const unregister = handoff.registerStudioAgentBuilder(createStudioAgentBuilderOpener({
      openBuildFlow: (draft) => { const { request, done } = requestOpenBuildAgent(draft, Date.now(), { timeoutMs: 0 }); pendingReq = request; return done },
    }))
    try {
      assert.equal(changes, 1)
      let doneFlag = false
      const inflight = handoff.handOffToStudioAgentBuilder({ provider: 'deepseek', providerLabel: 'DeepSeek', model: 'deepseek-v4-pro' }).then((res) => { doneFlag = true; return res })
      await new Promise((r) => setTimeout(r, 15))
      assert.equal(doneFlag, false, 'handoff must wait until draft creation finishes')
      settleOpenRequest(pendingReq, { ok: true, draftId: 'draft-1' })
      assert.equal((await inflight).ok, true)
      const noProjectP = handoff.handOffToStudioAgentBuilder({ provider: 'deepseek', providerLabel: 'DeepSeek', model: 'deepseek-v4-pro' }, { justSaved: false })
      await new Promise((r) => setTimeout(r, 5))
      settleOpenRequest(pendingReq, { ok: false, reason: 'no_project' })
      const noProj = await noProjectP
      assert.equal(noProj.ok, false)
      assert.equal(noProj.reason, 'no_project')
      assert.equal(noProj.detail.includes('Your key is saved'), false)
    } finally { unregister(); unsub() }
    assert.equal(changes, 2)

    // 앱의 타이머는 unref 되므로 Node 가 먼저 끝나지 않게 시험이 직접 만료시킨다.
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const timed = requestOpenBuildAgent({ provider: 'deepseek', providerLabel: 'DeepSeek', model: 'deepseek-v4-pro' }, Date.now(), { timeoutMs: 15 })
    takeOpenRequest(timed.request)
    const sig = openRequestSignal(timed.request)
    assert.equal(sig.aborted, false)
    t.mock.timers.tick(15)
    assert.deepEqual(await timed.done, { ok: false, reason: 'chat_unavailable' })
    assert.equal(sig.aborted, true)
    assert.equal(openRequestSignal(timed.request).aborted, true)
    settleOpenRequest(timed.request, { ok: true, draftId: 'late-draft' })

    const inflight1 = requestOpenBuildAgent({ provider: 'deepseek', model: 'deepseek-v4-pro' }, Date.now(), { timeoutMs: 0 })
    takeOpenRequest(inflight1.request)
    requestOpenAgent('helper')
    assert.equal(inflight1.signal.aborted, true)
    assert.deepEqual(await inflight1.done, { ok: false, reason: 'cancelled' })

    const inflight2 = requestOpenBuildAgent({ provider: 'deepseek', model: 'deepseek-v4-pro' }, Date.now(), { timeoutMs: 0 })
    takeOpenRequest(inflight2.request)
    cancelActiveBuildRequest('chat_unavailable')
    assert.equal(inflight2.signal.aborted, true)
    assert.deepEqual(await inflight2.done, { ok: false, reason: 'chat_unavailable' })

    const unregSwap = handoff.registerStudioAgentBuilder(async () => ({ ok: true, draft: { provider: 'deepseek', providerLabel: 'DeepSeek', model: 'other-model' } }))
    try {
      const swapped = await handoff.handOffToStudioAgentBuilder({ provider: 'deepseek', providerLabel: 'DeepSeek', model: 'deepseek-v4-pro' })
      assert.equal(swapped.ok, false)
      assert.equal(swapped.reason, 'model_mismatch')
    } finally { unregSwap() }
  })

  test('openRequestAction validates build-agent drafts cleanly', () => {
    const now = 100_000
    assert.deepEqual(
      openRequestAction({ kind: 'build-agent', provider: 'DeepSeek', providerLabel: 'DeepSeek', model: 'vendor/m1', at: now }, now),
      { kind: 'build-agent', provider: 'deepseek', providerLabel: 'DeepSeek', model: 'vendor/m1' },
    )
    assert.equal(openRequestAction({ kind: 'build-agent', provider: 'deepseek', model: 'bad\nmodel', at: now }, now), null)
    assert.equal(openRequestAction({ kind: 'build-agent', provider: '../evil', model: 'm1', at: now }, now), null)
    assert.equal(openRequestAction({ kind: 'build-agent', provider: 'deepseek', model: 'm1', at: now - 300_000 }, now), null)
  })
})
