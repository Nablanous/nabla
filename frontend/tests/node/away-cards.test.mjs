// 다른 컴퓨터의 대화에 선 나머지 카드(D886) - 팀 · 요약 · 도구 · 평가 · 능력 · 스웜 · 시험 · 공급자 · 루틴이 무엇을 그 컴퓨터에 보내고, 못 한 까닭을 어떻게 읽는가. 에이전트 카드는 away-builder.test.mjs 다.
// 그 컴퓨터가 무엇을 받고 무엇을 거절하는가는 tests/surface/test_away_cards.py · test_away_runs.py, 카드의 모습과 누름은 runtime 의 awayCards.browser.test.tsx 가 본다.
import assert from 'node:assert/strict'
import test, { beforeEach } from 'node:test'
import { DOOR, UNHEARD, asked, awayBuilder, awayRoutines, computer, failure, fresh, provideRuntimeRoutines, read, said, setRuntimeComputers, startRuntime } from './awayComputer.mjs'

const CARD = { thread: 'thread-1', item: 'item-1' }
const RUN = 'GET chat-cards/run?thread=thread-1&item=item-1'
const TEAM = { id: 'bracket_team', name: 'Bracket Team', goal: 'Design a bracket.', lead: 'claude', members: [{ agent: 'editor', role: 'Editor' }, { agent: 'claude', role: 'Designer' }] }
const WORKFLOW = { id: 'bracket_flow', name: 'Bracket Flow', description: 'From brief to a part.', steps: [{ id: 'draft', agent: 'claude', name: 'Draft', task: 'Draft it.', after: [] },
  { id: 'check', agent: 'editor', name: 'Check', task: 'Check it.', after: ['draft'] }] }
const TOOL = { id: 'plate_area', name: 'Plate area', description: 'Area of a plate', operation: 'script', expression: 'def run(): ...', tests: [], baseVersion: 'v1' }
const EVAL = { id: 'fits_the_brief', name: 'Fits the brief', description: 'The part matches.', criteria: ['Every dimension matches.'] }
const DECISION = { threadId: 'thread-1', messageId: 'message-1', action: 'accept', selected_ids: ['review'] }
const SWARM = { title: 'Typed API', goal: 'Type the API', doneWhen: [], agents: ['claude'], access: 'full' }
const TEST = { agent: 'editor', name: 'Integrals', evalId: 'integrals', access: 'read', setups: [JSON.stringify(['own', 'editor', '', ''])] }
const page = (over) => ({ run: { run_id: 'r1', goal: 'Type the API', state: 'running', status: null, error: null, resets_at: null, can_resume: false, swarm: { phase: 'working', counts: { total: 4, done: 1 } }, ...over } })
const document = (ident) => ([, body]) => body.team.meta.id === ident
const is = (wanted) => ([, body]) => { assert.deepEqual(body, wanted); return true }

/** 사람이 누르는 것마다: 무엇을 어디에 보내는가, 답, 못 했을 때의 첫 줄 */
const PRESSES = {
  team: { press: (card) => card.saveTeam(TEAM, ['editor']), at: 'teams', sends: (sent) => document(TEAM.id)(sent) && sent[1].opens.length === 0, fails: "Couldn't create Bracket Team" },
  workflow: { press: (card) => card.saveWorkflow(WORKFLOW), at: 'teams', sends: (sent) => document(WORKFLOW.id)(sent) && sent[1].opens.length === 0, fails: "Couldn't create Bracket Flow" },
  tool: { press: (card) => card.saveTool(TOOL), at: 'tools', sends: is(TOOL), fails: "Couldn't save Plate area" },
  eval: { press: (card) => card.saveEval(EVAL), at: 'evals', sends: ([, { definition }]) => definition.id === EVAL.id && definition.criteria.length === 1, fails: "Couldn't create Fits the brief" },
  attach: { press: (card) => card.attachEval(EVAL, { target: 'agent', targetId: 'editor' }), at: 'evals/attach', sends: is({ eval: EVAL.id, target: 'agent', targetId: 'editor' }), fails: "Couldn't attach Fits the brief" },
  swarm: { press: (card) => card.swarm.start(CARD, SWARM), at: 'swarm', sends: is({ ...CARD, goal: 'Type the API', permission: 'full', swarm: { title: 'Typed API', agents: ['claude'] } }), fails: "Couldn't start the swarm", looks: true, gives: 'r1' },
  stop: { press: (card) => card.swarm.stop(CARD), at: 'run/stop', sends: is(CARD), fails: "Couldn't stop the swarm", looks: true },
  resume: { press: (card) => card.swarm.resume(CARD), at: 'run/resume', sends: is(CARD), fails: "Couldn't resume the swarm", looks: true, gives: 'r1' },
  exam: { press: (card) => card.test.start(CARD, TEST), at: 'test', sends: is({ ...CARD, agent: 'editor', permission: 'research', eval: 'integrals', compare: [{ kind: 'own' }] }), fails: "Couldn't start the test", looks: true, gives: 'r1' },
  use: { press: (card) => card.test.apply(CARD, 'evr_1'), at: 'run/use', sends: is(CARD), fails: "Couldn't set the agent up", looks: true },
}
const at = (what) => `POST chat-cards/${PRESSES[what].at}`
const pressed = (what, answer, more) => PRESSES[what].press(awayBuilder(computer({ [at(what)]: answer, [RUN]: [200, page()], ...more })))
const settle = async () => { for (let i = 0; i < 20; i += 1) await new Promise((resolve) => setImmediate(resolve)) }
beforeEach(fresh)

test('one press asks that computer once for just what the card shows', async () => {
  for (const [what, { sends, looks, gives }] of Object.entries(PRESSES)) {
    const got = await pressed(what, [200, { id: 'x', run_id: 'r1', agent: 'editor' }])
    if ('gives' in PRESSES[what]) assert.equal(got, gives, what)
    assert.deepEqual(asked.map(([key]) => key), [at(what), ...(looks ? [RUN] : [])], what)
    assert.ok(sends(asked[0]), `${what}: ${JSON.stringify(asked[0])}`)
    asked.length = 0
  }
})

test('a door that says no made nothing: every card shows its line and the agent never hears it', async () => {
  for (const [what, { fails }] of Object.entries(PRESSES)) {
    for (const code of Object.keys(DOOR)) {
      assert.deepEqual(await failure(pressed(what, said(DOOR, code))), { message: fails, cause: DOOR[code][1], unreached: true }, `${what} ${code}`)
      await settle()
      assert.deepEqual(asked.splice(0).map(([key]) => key), [at(what)], `${what} ${code}`)
    }
  }
})

test('an answer that never came gives no reason, and a card that started something looks again by itself', async () => {
  for (const [what, { fails, looks }] of Object.entries(PRESSES)) {
    for (const [lost, answer] of UNHEARD) {
      const { message, cause, unreached } = await failure(pressed(what, answer))
      assert.deepEqual([message.startsWith(fails), cause, unreached], [true, undefined, undefined], `${what} ${lost}`)
      await settle()
      assert.deepEqual(asked.splice(0).map(([key]) => key), [at(what), ...(looks ? [RUN] : [])], `${what} ${lost}`)
    }
  }
})

test('what that computer itself refuses reads as it does on this one', async () => {
  const refusals = { team: 409, workflow: 409, tool: 400, eval: 409, attach: 404, swarm: 400, resume: 400, exam: 409, use: 400 }
  for (const [what, status] of Object.entries(refusals)) {
    const { message, cause, unreached } = await failure(pressed(what, [status, { detail: 'That name is taken there' }]))
    assert.deepEqual([message.startsWith(PRESSES[what].fails), cause, unreached], [true, 'That name is taken there', undefined], what)
  }
  // 지나가는 문제는 계획을 고칠 일이 아니다
  for (const [what, status] of [['swarm', 409], ['swarm', 429], ['exam', 429]]) assert.equal((await failure(pressed(what, [status, { detail: 'Another run is using this folder' }]))).cause, undefined, what)
})

test('a cost that waits for approval there started nothing', async () => {
  for (const what of ['swarm', 'resume', 'exam']) assert.equal(await pressed(what, [200, { run_id: null }]), null, what)
})

test('after a lost answer the card can tell its own team from another one', async () => {
  const CHECK = 'POST chat-cards/teams/check'
  const matches = (plan, answer) => awayBuilder(computer({ [CHECK]: answer })).matchesStructure(plan)
  assert.equal(await matches(TEAM, [200, { same: true }]), true)
  assert.ok(document(TEAM.id)(asked[0]))
  assert.equal(await matches(WORKFLOW, [200, { same: false }]), false)
  assert.ok(document(WORKFLOW.id)(asked[1]))
  assert.equal(await matches(TEAM, [404, { detail: 'Team not found' }]), false)
  assert.deepEqual(await failure(matches(TEAM, said(DOOR, 'computer_offline'))), { message: DOOR.computer_offline[1], cause: DOOR.computer_offline[1], unreached: true })
  await assert.rejects(matches(TEAM, null))
})

test('a suggestion is decided there, and its answer comes back as it was given', async () => {
  const decide = (answer) => awayBuilder(computer({ 'POST chat-cards/capability': answer })).decideCapability(DECISION)
  assert.deepEqual(await decide([200, { status: 'applied', agentId: 'editor' }]), { status: 'applied', agentId: 'editor' })
  assert.deepEqual(asked, [['POST chat-cards/capability', DECISION]])
  assert.deepEqual(await failure(decide(said(DOOR, 'client_not_approved'))), { message: DOOR.client_not_approved[1], cause: DOOR.client_not_approved[1], unreached: true })
  for (const [, answer] of UNHEARD.slice(0, 4)) assert.equal((await failure(decide(answer))).cause, undefined)
})

test('a summary draws the teams of that computer, without the ones deleted there', async () => {
  const TEAMS = 'GET chat-cards/teams?id=bracket_team&id=bracket_flow'
  const node = (id, agent) => ({ id, kind: 'agent', agent_ref: agent, role: { title: id } })
  const flow = { meta: { id: 'bracket_flow', name: 'Bracket Flow' }, policy: { orchestration: {} }, graph: { nodes: [node('draft', 'claude'), node('check', 'editor')], edges: [{ from: 'draft', to: 'check' }] } }
  const { data } = await read(awayBuilder(computer({ [TEAMS]: [200, { teams: { bracket_flow: flow } }] })).saved({ team: 'bracket_team', workflow: 'bracket_flow' }))
  assert.equal(data.team, undefined)
  assert.deepEqual([data.workflow.name, data.workflow.nodes.map(({ agent, after }) => [agent, after.join()])], ['Bracket Flow', [['claude', ''], ['editor', 'draft']]])
  const closed = await read(awayBuilder(computer({ [TEAMS]: said(DOOR, 'computer_offline') })).saved({ team: 'bracket_team', workflow: 'bracket_flow' }))
  assert.deepEqual([closed.phase, closed.data, closed.error.cause], ['failed', null, DOOR.computer_offline[1]])
})

test('who can work, on which model, and why it cannot start is what that computer says', async () => {
  const worker = (id, over) => ({ id, name: id, usable: true, default: true, held: null, remaining: 40, metered: false, model: 'codex:gpt-6.3-astra', coordinator: true, why: [], ...over })
  const answer = { workers: [worker('codex'), worker('grok', { usable: false, default: false, why: 'At its limit' }),
    worker('opencode', { usable: false, default: false, why: 'Nobody said how it is billed', ask: 'opencode' })], defaults: { max_workers: 8 }, refused: null,
    plan: { agents: ['codex'], coordinator: 'codex', tools: ['type_check'], programs: [], can_start: 3, missing: [], experts: [], models: { workers: [{ agent: 'codex', model: 'gpt-6.3-astra', effort: 'high', why: ['Best at code'] }], coordinator: null } } }
  const there = { 'GET chat-cards/models': [200, { models: [] }], 'POST chat-cards/crew': [200, answer] }
  const builder = awayBuilder(computer(there))
  const { data } = await read(builder.swarm.crew({ goal: 'Type it', agents: null }))
  assert.deepEqual([data.agents.map(({ id, effort, left }) => [id, effort, left]), data.away.map(({ id, reason }) => [id, reason]), data.asks, data.joined, data.lead, data.atOnce, data.problem],
    [[['codex', 'high', 40]], [['grok', 'At its limit']], [{ id: 'opencode', name: 'opencode' }], ['codex'], 'codex', 3, null])
  assert.equal(builder.swarm.bill, undefined)                                            // 값을 치르는 길은 그 컴퓨터 앞에서 답한다
  there['POST chat-cards/crew'] = [200, { ...answer, plan: null, refused: 'Nobody can work on this now' }]
  assert.equal((await read(builder.swarm.crew({ goal: 'Another', agents: null }))).data.problem, 'Nobody can work on this now')
  assert.deepEqual(asked.map(([key]) => key).sort(), ['GET chat-cards/models', 'POST chat-cards/crew', 'POST chat-cards/crew'])   // 모델의 이름은 한 번만 묻는다
  there['POST chat-cards/crew'] = said(DOOR, 'remote_access_needed')
  assert.equal((await read(builder.swarm.crew({ goal: 'A third', agents: null }))).error.cause, DOOR.remote_access_needed[1])
})

test('a test is planned and scored with the names of that computer', async () => {
  const setup = { key: 'own', kind: 'own', agent: 'editor', harness: 'Codex', entry: 'codex', model: 'gpt-6.3-astra', effort: null, differs: [], picked: true, blocked: null, remaining: 40, metered: false, good_enough: true, why: [], left_out: [] }
  const plan = { eval: { name: 'Integrals' }, agent: { name: 'Editor' }, tasks: [], setups: [setup], judge: null, problems: [], left: [], repeat: 1, most: { calls: 4 } }
  const there = { 'GET chat-cards/models': [200, { models: [] }], 'POST chat-cards/test-plan': [200, { plan, refused: null }] }
  const { test: exam } = awayBuilder(computer(there))
  const ask = { agent: 'editor', name: 'Integrals', evalId: 'integrals', access: 'read' }
  const { data } = await read(exam.plan(ask))
  assert.deepEqual([data.agent, data.most, data.setups.map(({ harness, picked }) => [harness, picked]), data.problem], ['Editor', 4, [['Codex', true]], null])
  there['POST chat-cards/test-plan'] = [200, { plan: null, refused: 'That eval was deleted' }]
  assert.equal((await read(exam.plan({ ...ask, evalId: 'gone' }))).data.problem, 'That eval was deleted')
})

test('a card that started something follows it there while it runs, through a dropped read', async (t) => {
  const there = { [RUN]: [200, page()] }
  const source = awayBuilder(computer(there)).swarm.look(CARD)
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const step = async (answer) => { there[RUN] = answer; t.mock.timers.tick(5_000); await settle() }
  const stop = source.subscribe(() => {})
  await settle()
  assert.deepEqual([source.current().data.run.status, source.current().data.run.done], ['running', 1])
  await step(said(DOOR, 'computer_offline'))
  assert.equal(source.current().data.run.done, 1)
  await step([200, page({ state: 'done', status: 'completed', swarm: { phase: null, counts: { total: 4, done: 4 } } })])
  assert.deepEqual([source.current().data.run.status, source.current().data.run.done, asked.length], ['completed', 4, 3])
  await step([200, page()])
  assert.equal(asked.length, 3)
  stop()
})

test('a provider is connected there, or the card says what is left to do there', async () => {
  const row = (over) => ({ id: 'codex', name: 'Codex', also: ['OpenAI'], agentId: 'codex', worksIn: 'chat', connected: false, ...over })
  const running = { instanceId: 'codex', name: 'Codex', useInChat: true, enabled: true, refusal: null, instance: { enabled: true, installed: true, status: 'ready', message: null, pendingEnabled: null } }
  const look = async ({ of = {}, refusal = null, status = {}, engine = {} }) => {
    const answer = { connectable: [row(of)], installed: [{ agentId: 'codex', refusal }], statuses: { codex: status },
      engines: { agents: { codex: { instanceId: 'codex', refusal: null } }, engines: [{ ...running, instance: { ...running.instance, ...engine } }] } }
    const { connect } = awayBuilder(computer({ 'GET chat-cards/providers': [200, answer] }))
    assert.equal(connect.run, undefined)
    const { data } = await read(connect.look('OpenAI'))
    assert.deepEqual([data.name, data.agentId, data.command, data.guide, data.note], ['ChatGPT', of.agentId === null ? null : 'codex', null, null, null])
    return [data.connected, data.step, data.why]
  }
  const signedIn = { installed: true, logged_in: true }
  assert.deepEqual(await look({ of: { connected: true } }), [true, null, null])
  assert.deepEqual(await look({ status: { installed: true, logged_in: false } }), [false, 'signin', null])
  assert.deepEqual(await look({ status: signedIn, refusal: { code: 'signed_out', message: 'x' } }), [false, 'signin', null])
  assert.deepEqual(await look({ of: { agentId: null } }), [false, null, 'Set it up on that computer'])
  assert.deepEqual(await look({ status: { installed: false } }), [false, null, 'Install it on that computer'])
  assert.deepEqual(await look({ status: signedIn, refusal: { code: 'not_installed', message: 'x' } }), [false, null, 'Install it on that computer'])
  assert.deepEqual(await look({ status: signedIn, refusal: { code: 'key_missing', message: 'x' } }), [false, null, 'Add its key on that computer'])
  assert.deepEqual(await look({ status: signedIn, refusal: { code: 'disabled', message: 'x' } }), [false, null, 'Turn it on from that computer'])
  assert.deepEqual(await look({ status: signedIn, refusal: { code: 'engine_outdated', message: 'Update Chat first' } }), [false, null, 'Update Chat first'])
  assert.deepEqual(await look({ status: signedIn, refusal: { code: 'account_unverified', message: 'x' } }), [false, null, null])     // 스스로 풀린다
  assert.deepEqual(await look({ of: { connected: true }, engine: { status: 'error', message: "Codex didn't start" } }), [false, null, "Codex didn't start"])
  assert.deepEqual(await look({ of: { connected: true }, engine: { status: 'error', message: 'Signed in as someone@example.com' } }), [false, null, null])
  const { connect } = awayBuilder(computer({ 'GET chat-cards/providers': said(DOOR, 'computer_offline') }))
  assert.equal((await read(connect.look('Codex'))).error.cause, DOOR.computer_offline[1])
})

/* ── 루틴 ─────────────────────────────────────────────────────────── */

const ROUTINE = 'GET chat-cards/routines/monday_check'
const ON = 'POST chat-cards/routines/monday_check/on'
const START = 'POST chat-cards/routines/monday_check/run'
const monday = (over = {}, status = {}) => [200, {
  routine: { kind: 'routine', id: 'monday_check', name: 'Monday thesis check', runner: 'agent', enabled: false, owner: { agent_id: 'thesis_checker' }, consent: 'mark-1', project_id: 'p-1',
    trigger: { kind: 'schedule', cron: '0 9 * * 1', timezone: 'Asia/Seoul' }, task: { template: 'Read the newest chapter.' }, notify: { when: 'changed' }, status,
    chat: { permission: 'ask', conversation: 'new', model: 'claude-opus-5-6', effort: 'high' }, ...over },
  agent: { id: 'thesis_checker', name: 'Thesis Checker', harness_id: 'claude', engine: { model_id: 'claude-code' } }, team: null, project: { project_id: 'p-1', name: 'thesis' },
  models: [{ id: 'claude-code', interface: 'cli', provider: 'anthropic', cli_model: 'claude-opus-5-6', submodels: ['claude-opus-5-6'] }],
}]
async function routine(answers = {}) {
  const there = { [ROUTINE]: monday(), ...answers }
  const cards = awayRoutines(computer(there))
  const stop = cards.follow('monday_check').subscribe(() => {})
  await settle()
  stop()
  asked.length = 0
  return { cards, there, now: () => cards.follow('monday_check').current() }
}

test('a routine shows what that computer has, with its names', async () => {
  const { now, cards } = await routine()
  const { name, owner, on, permission, facts } = now()
  assert.deepEqual([name, owner, on, permission], ['Monday thesis check', { kind: 'agent', id: 'thesis_checker', name: 'Thesis Checker', driver: 'claudeAgent' }, false, 'Supervised'])
  assert.deepEqual(facts.filter(({ title }) => ['Agent', 'Model', 'Project'].includes(title)).map(({ text }) => text), ['Thesis Checker', 'Claude Opus 5.6 · High', 'thesis'])
  assert.equal(cards.trouble('monday_check'), null)
  const off = await routine({ [ROUTINE]: monday({ turned_off: { by: 'basic:codex', reason: 'No access', at: '2026-12-29T00:00:00+00:00', changed: true } }) })
  assert.deepEqual(off.now().turnedOff, { by: 'Codex', reason: 'No access', changed: true })
  const led = await routine({ [ROUTINE]: monday({ turned_off: { by: 'squad--care', name: 'Care team', reason: 'No access' } }) })
  assert.deepEqual(led.now().turnedOff, { by: 'Care team', reason: 'No access' })
  const gone = await routine({ [ROUTINE]: [404, { detail: 'Routine not found' }] })
  assert.deepEqual([gone.now(), gone.cards.trouble('monday_check')], [null, null])
  const closed = await routine({ [ROUTINE]: said(DOOR, 'computer_offline') })
  assert.deepEqual([closed.now(), closed.cards.trouble('monday_check')], [null, DOOR.computer_offline[1]])
})

test('turning it on and running it says what the person had read, and the card shows it', async () => {
  const { cards, there, now } = await routine({ [ON]: [200, { id: 'monday_check' }], [START]: [200, { status: 'running', reason: null }] })
  there[ROUTINE] = monday({ enabled: true })
  await cards.turnOn('monday_check')
  assert.deepEqual([asked.splice(0), now().on], [[[ON, { seen: 'mark-1' }], [ROUTINE]], true])
  there[ROUTINE] = monday({ enabled: true }, { active: 'r-1', active_chat: { thread_id: 't-1' } })
  await cards.run('monday_check')
  assert.deepEqual([asked.splice(0), now().running, now().threadId], [[[START, { seen: 'mark-1' }], [ROUTINE]], true, 't-1'])
  there[START] = [200, { status: 'skipped', reason: 'nabla_paused' }]
  assert.equal((await failure(cards.run('monday_check'))).cause, undefined)
})

test('a Decision refusal or wait reaches the remote Chat card without a success message', async () => {
  const { cards, there, now } = await routine({
    [START]: [200, { status: 'failed', reason: 'decision_denied' }],
    [ON]: [409, { detail: 'Turn on this routine on the computer where it runs.' }],
  })
  assert.match((await failure(cards.run('monday_check'))).message, /computer/)
  assert.match((await failure(cards.turnOn('monday_check'))).message, /computer/)
  there[START] = [200, { status: 'waiting' }]
  assert.match((await failure(cards.run('monday_check'))).message, /waiting/i)
  assert.equal(now().on, false)
})

test('a routine that was not turned on says why in one line', async () => {
  for (const [answer, why] of [[[409, { detail: 'This changed. Read it again' }], 'this changed. Read it again'], ...Object.keys(DOOR).map((code) => [said(DOOR, code), DOOR[code][1].slice(1)])]) {
    const { cards, now } = await routine({ [ON]: answer })
    const { message } = await failure(cards.turnOn('monday_check'))
    assert.ok(message.startsWith("Couldn't turn on this routine — ") && message.includes(why) && message.length <= 100, message)
    assert.equal(now().on, false)
  }
})

test('a lost answer is looked at again: what did happen is not called a failure', async () => {
  for (const [lost, answer] of UNHEARD) {
    const { cards, there } = await routine({ [ON]: answer, [START]: answer })
    assert.match((await failure(cards.turnOn('monday_check'))).message, /^Couldn't turn on this routine/, lost)
    there[ROUTINE] = monday({ enabled: true }, { active: 'r-1' })
    await cards.turnOn('monday_check')
    await cards.run('monday_check')
  }
  // 거절은 그 컴퓨터가 한 말이다 - 이미 켜져 있어도 거절이다
  const { cards, there } = await routine({ [ON]: [409, { detail: 'This changed. Read it again' }] })
  there[ROUTINE] = monday({ enabled: true })
  await failure(cards.turnOn('monday_check'))
})

test('a chat gets the routines of its own computer, and none where Nabla cannot ask', async () => {
  const mine = {}
  provideRuntimeRoutines(mine, awayRoutines)
  const { host } = await startRuntime()
  setRuntimeComputers([{ environmentId: 'env-laptop', deviceId: 'dev-laptop', name: 'Laptop' }])
  assert.deepEqual([host.routines, host.routinesFor('env-laptop'), host.routinesFor('env-other')], [mine, awayRoutines('dev-laptop'), null])
  setRuntimeComputers([])
  assert.equal(host.routinesFor('env-laptop'), null)
})

const REQUEST_ID = 'sur_' + 'a'.repeat(32)
const SETUP = `GET chat-cards/setup-requests/${REQUEST_ID}`
const APPROVE = `POST chat-cards/setup-requests/${REQUEST_ID}/approve`
const DECLINE = `POST chat-cards/setup-requests/${REQUEST_ID}/decline`
const CHOICES = { permission: ['plan', 'ask', 'edits', 'auto'], runtime_seconds: [900, 1800, 3600, 7200, 14400] }
const setupView = (over = {}, { set = {}, asked = 'mark-1' } = {}) => {
  const [, { routine: base, agent, project, models }] = monday()
  return [200, {
    request: {
      id: REQUEST_ID, kind: 'routine', state: 'pending', change: 'create', thread_id: 'chat-1',
      before: null,
      after: {
        ...base, enabled: true,
        chat: { ...base.chat, permission: set.permission ?? 'ask' },
        limits: { runtime_seconds: set.runtime_seconds ?? 3600 },
      },
      problem: null, asked_mark: asked,
      mark: [asked, set.permission, set.runtime_seconds].filter(Boolean).join('-'),
      raises: set.permission === 'auto' ? ['permission'] : [],
      warnings: [], choices: CHOICES, ...over,
    },
    agents: [agent], teams: [{ meta: { id: 'care', name: 'Care team' } }], projects: [project], models,
  }]
}
async function openSetup(answers = {}, id = REQUEST_ID) {
  const there = { [SETUP]: setupView(), ...answers }
  const cards = awayRoutines(computer(there))
  const source = cards.setup(id, 'monday_check', 'chat-1')
  const stop = source.subscribe(() => {})
  await settle()
  stop()
  return { cards, source, there }
}

test('a setup request of another computer is read and approved only through that computer, with its names', async () => {
  const { source } = await openSetup({ [APPROVE]: [200, { state: 'applied' }] })
  const card = source.current()
  assert.equal(card.state, 'pending')
  assert.deepEqual(card.routine.owner, { kind: 'agent', id: 'thesis_checker', name: 'Thesis Checker', driver: 'claudeAgent' })
  assert.equal(card.fields.find(({ key }) => key === 'model').after, 'Claude Opus 5.6 · High')
  assert.equal(card.fields.find(({ key }) => key === 'project').after, 'thesis · p-1')
  assert.equal(source.trouble(), null)
  assert.deepEqual(asked.splice(0), [[SETUP]])
  await source.decide(card, 'approve')
  assert.deepEqual(asked.splice(0), [[APPROVE, { seen: 'mark-1' }]])
  assert.deepEqual(source.current(), { state: 'applied' })
})

test('picks on another computer ask that computer and approve sends the picked values', async () => {
  const { source } = await openSetup({
    [`${SETUP}?permission=auto`]: setupView({}, { set: { permission: 'auto' } }),
    [`${SETUP}?permission=auto&runtime_seconds=14400`]: setupView({}, { set: { permission: 'auto', runtime_seconds: 14400 } }),
    [APPROVE]: [200, { state: 'applied' }],
  })
  asked.length = 0
  await source.choose({ permission: 'auto' })
  await source.choose({ runtime_seconds: 14400 })
  const shown = source.current()
  assert.equal(shown.choices.permission.value, 'auto')
  assert.equal(shown.choices.time_limit.value, 14400)
  await source.decide(shown, 'approve')
  assert.deepEqual(asked, [
    [`${SETUP}?permission=auto`],
    [`${SETUP}?permission=auto&runtime_seconds=14400`],
    [APPROVE, { seen: 'mark-1-auto-14400', set: { permission: 'auto', runtime_seconds: 14400 } }],
  ])
  assert.deepEqual(source.current(), { state: 'applied' })
})

test('declining a setup request on another computer sends an empty body and settles', async () => {
  const { source } = await openSetup({ [DECLINE]: [200, { state: 'declined' }] })
  asked.length = 0
  await source.decide(source.current(), 'decline')
  assert.deepEqual(asked, [[DECLINE, {}]])
  assert.deepEqual(source.current(), { state: 'declined' })
})

test('a setup request that changed on that computer re-reads and waits for a second press', async () => {
  const { source, there } = await openSetup({
    [APPROVE]: () => {
      if (there[SETUP] === changed) return [200, { state: 'applied' }]
      there[SETUP] = changed
      return [409, { detail: 'The settings changed. Review the request again.' }]
    },
  })
  const changed = setupView({ mark: 'mark-2', asked_mark: 'mark-2' })
  const first = source.current()
  await assert.rejects(source.decide(first, 'approve'), { changed: true })
  const second = source.current()
  assert.equal(second.revision, first.revision + 1)
  await assert.rejects(source.decide(first, 'approve'), { changed: true })
  await source.decide(second, 'approve')
  assert.deepEqual(source.current(), { state: 'applied' })
})

test('a lost setup decision answer settles when the fresh read matches what was pressed', async () => {
  for (const [lost, answer] of UNHEARD) {
    const { source, there } = await openSetup({ [APPROVE]: answer, [DECLINE]: answer })
    await assert.rejects(source.decide(source.current(), 'approve'), /.+/, lost)
    there[SETUP] = setupView({ state: 'applied' })
    await source.decide(source.current(), 'approve')
    assert.deepEqual(source.current(), { state: 'applied' }, lost)

    const dec = await openSetup({ [DECLINE]: answer })
    dec.there[SETUP] = setupView({ state: 'declined' })
    await dec.source.decide(dec.source.current(), 'decline')
    assert.deepEqual(dec.source.current(), { state: 'declined' }, lost)
  }
  // 거절과 문의 거절은 답을 놓친 것이 아니다 - 이미 바뀌었어도 거절이다
  for (const refusal of [[409, { detail: 'Already decided' }], said(DOOR, 'computer_offline')]) {
    const { source, there } = await openSetup({ [APPROVE]: refusal })
    there[SETUP] = setupView({ state: 'applied' })
    await assert.rejects(source.decide(source.current(), 'approve'))
  }
})

test('an older computer maps 403 to local, while a door refusal is failed with its one line', async () => {
  const older = await openSetup({ [SETUP]: [403, { detail: 'Not open' }] })
  assert.deepEqual([older.source.current(), older.source.trouble()], [{ state: 'local' }, null])

  for (const code of ['computer_offline', 'remote_access_needed', 'update_needed']) {
    const shut = await openSetup({ [SETUP]: said(DOOR, code) })
    assert.deepEqual([shut.source.current(), shut.source.trouble()], [{ state: 'failed' }, DOOR[code][1]], code)
    shut.there[SETUP] = setupView()
    shut.source.retry()
    await settle()
    assert.deepEqual([shut.source.current().state, shut.source.trouble()], ['pending', null], code)
  }
})
