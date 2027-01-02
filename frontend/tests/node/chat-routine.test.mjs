// 채팅에서 저장한 Routine 의 카드(D823) - Routines 화면의 줄이 카드의 값으로 접히는가(lib/chatRoutine.js), 그 값을 읽고 사람의 단추를 보내는가(features/chat/routineCards.js).
// 끝의 묶음은 프로젝트가 스스로 시작하는 것을 묻는 카드(D890)가 같은 길로 읽고 답을 보내는가(features/chat/folderTrust.js)다.
import assert from 'node:assert/strict'
import path from 'node:path'
import test, { afterEach, beforeEach, describe } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chatRoutine, chatSetup } from '../../src/lib/chatRoutine.js'
import { agentRoutineRows } from '../../src/lib/routinesCopy.js'

const TASK = 'Read the newest chapter and list every claim without a source.'
const MONDAY = {
  kind: 'routine', id: 'monday_check', name: 'Monday thesis check', runner: 'agent', enabled: false, owner: { agent_id: 'thesis_checker' },
  trigger: { kind: 'schedule', cron: '0 9 * * 1', timezone: 'Asia/Seoul' }, task: { template: TASK }, notify: { when: 'changed' }, project_id: 'p-1',
  chat: { permission: 'ask', conversation: 'new', worktree: true, model: 'claude-opus-5-6', effort: 'high' }, status: {},
}
const WEEKLY = {
  kind: 'routine', id: 'weekly_care', name: 'Weekly care', runner: 'team', mode: 'maintain', enabled: true, owner: { team_id: 'care' },
  trigger: { kind: 'schedule', cron: '0 8 * * 1', timezone: 'Asia/Seoul' }, task: { template: 'Fix one small thing.' }, notify: { when: 'every_run' }, project_id: 'p-1',
  status: { next_run: '2026-12-28T08:00:00+09:00', active: 'run-9' },
}
const ROSTER = [{ id: 'thesis_checker', name: 'Thesis Checker' }]
const names = { roster: ROSTER, teams: [{ meta: { id: 'care', name: 'Care team' } }], projects: [{ project_id: 'p-1', name: 'thesis' }],
  driverOf: () => 'claudeAgent', modelOf: () => 'Claude Opus 5.6 · High' }
const fold = (definition) => chatRoutine(agentRoutineRows([definition])[0], names)

describe('what the card says', () => {
  test('who does what and when, and every text that turning it on allows', () => {
    const { facts, ...card } = fold(MONDAY)
    assert.deepEqual(card, {
      name: 'Monday thesis check', owner: { kind: 'agent', id: 'thesis_checker', name: 'Thesis Checker', driver: 'claudeAgent' },
      when: 'Every Monday at 09:00', permission: 'Supervised', task: TASK, on: false, turnedOff: null, running: false, next: null, threadId: null,
    })
    assert.deepEqual(facts, [
      { title: 'Agent', text: 'Thesis Checker' }, { title: 'Task', text: TASK }, { title: 'Schedule', text: 'Every Monday at 09:00 · Asia/Seoul' }, { title: 'Model', text: 'Claude Opus 5.6 · High' },
      { title: 'Permission', text: 'Supervised' }, { title: 'Project', text: 'thesis · New worktree' }, { title: 'Thread', text: 'New thread each run' },
      { title: 'Time limit', text: '1 hour' }, { title: 'Report', text: 'When the result changes' },
    ])
  })

  test('a report routine lists run and call limits between the time limit and report', () => {
    const { facts } = fold({ ...MONDAY, chat: undefined, limits: { daily_runs: 3, max_calls: 12 } })
    assert.deepEqual(facts.slice(-4), [
      { title: 'Time limit', text: '1 hour' },
      { title: 'Runs per day', text: '3' },
      { title: 'Calls per run', text: '12' },
      { title: 'Report', text: 'When the result changes' },
    ])
  })

  test('an agent turning it off is named separately from the owner, until it is on again', () => {
    const off = { by: 'basic:claudeAgent', reason: 'Runs would stop at the first command', at: '2026-12-29T09:00:00Z' }
    assert.deepEqual(fold({ ...MONDAY, turned_off: off }).turnedOff, { by: 'Claude', reason: off.reason })
    assert.deepEqual(fold({ ...WEEKLY, enabled: false, turned_off: { ...off, by: 'thesis_checker', reason: null } }).turnedOff,
      { by: 'Thesis Checker', reason: '' })
    assert.deepEqual(fold({ ...MONDAY, turned_off: { ...off, by: 'basic:codex' } }).turnedOff, { by: 'Codex', reason: off.reason })
    assert.deepEqual(fold({ ...MONDAY, turned_off: { ...off, changed: true } }).turnedOff,
      { by: 'Claude', reason: off.reason, changed: true })
    assert.equal(fold({ ...WEEKLY, turned_off: off }).turnedOff, null)
    assert.equal(fold({ ...MONDAY, turned_off: {} }).turnedOff, null)
  })

  test('whoever turned it off has the name it has elsewhere, never an id', () => {
    const roster = [...ROSTER, { id: 'claude-2', name: 'Claude Code (Account 2)' }]
    const by = (turned_off) => chatRoutine(agentRoutineRows([{ ...MONDAY, turned_off }])[0], { ...names, roster }).turnedOff.by
    // 팀 리드와 바깥 앱은 로스터에 없다 - 서버가 이름을 함께 보낸다
    assert.equal(by({ by: 'squad--care', name: 'Care team' }), 'Care team')
    assert.equal(by({ by: 'basic:mcp-claude-code', name: 'Claude Code' }), 'Claude Code')
    // 이름을 보내지 않는 앞 판의 컴퓨터
    assert.equal(by({ by: 'basic:hub-claude-2' }), 'Claude Code (Account 2)')
    assert.deepEqual([by({ by: 'deleted_agent' }), by({ by: 'basic:unknown' })], ['Deleted agent', 'an agent'])
  })

  test('one that only reports says that it only reads', () => {
    const report = { ...MONDAY, chat: undefined }
    assert.deepEqual([fold(report).permission, fold({ ...report, network: true }).permission], ['Read-only', 'Read-only with web access'])
  })

  test('a team says how far it may go instead of a chat permission', () => {
    const card = fold(WEEKLY)
    assert.deepEqual([card.owner, card.permission, card.on, card.running, card.next], [{ kind: 'team', id: 'care', name: 'Care team', driver: null }, 'Maintain (worktree and Draft PR)', true, true, '2026-12-28T08:00:00+09:00'])
    assert.deepEqual(card.facts.filter(({ title }) => ['Mode', 'Web access', 'Report'].includes(title)), [
      { title: 'Mode', text: 'Maintain (worktree and Draft PR)' }, { title: 'Web access', text: 'Not allowed' }, { title: 'Report', text: 'After every run' }])
  })

  test('a team in Chat has a permission instead, and runs on what its lead has', () => {
    const { mode, ...care } = WEEKLY
    const card = fold({ ...care, limits: { runtime_seconds: 14400 }, chat: { permission: 'edits', conversation: 'new', worktree: true } })
    assert.deepEqual([card.owner, card.permission], [{ kind: 'team', id: 'care', name: 'Care team', driver: null }, 'Auto-accept edits'])
    assert.deepEqual(card.facts.map(({ title, text }) => (title === 'Task' ? title : `${title}: ${text}`)), [
      'Agent team: Care team', 'Task', 'Schedule: Every Monday at 08:00 · Asia/Seoul', 'Permission: Auto-accept edits',
      'Project: thesis · New worktree', 'Thread: New thread each run', 'Time limit: 4 hours', 'Report: After every run'])
  })

  test('a Chat review must not promise the report-only web restriction', () => {
    const [chat, report] = agentRoutineRows([MONDAY, { ...MONDAY, chat: undefined }])
    const web = (row) => chatSetup(null, row, [], names).fields.find(({ key }) => key === 'web')?.after
    assert.equal(web(chat), undefined)
    assert.equal(web(report), 'Not allowed')
  })

  test('same names cannot hide different projects or owners in a setup request', () => {
    const [before, after] = agentRoutineRows([MONDAY, { ...MONDAY, project_id: 'p-2', owner: { agent_id: 'other' } }])
    const roster = [...ROSTER, { ...ROSTER[0], id: 'other' }]
    const review = (projects) => chatSetup(before, after, [], { roster, projects }).fields
    const project = (id, path) => ({ project_id: id, name: 'Thesis', clones: [{ path }] })
    const changed = review([project('p-1', '/work/a'), project('p-2', '/work/b')])
    assert.deepEqual(changed.filter((f) => f.before !== f.after).map(({ key }) => key), ['owner', 'project'])
    const owner = changed.find((f) => f.key === 'owner')
    assert.match(owner.before, /Thesis Checker.*thesis_checker/)
    assert.match(owner.after, /Thesis Checker.*other/)
    const [team] = agentRoutineRows([{ ...WEEKLY, owner: { team_id: 'checkers' } }])
    const teams = [{ meta: { id: 'checkers', name: 'Thesis Checker' } }]
    const taken = chatSetup(before, team, [], { ...names, teams }).fields.find((f) => f.key === 'owner')
    assert.deepEqual([taken.before, taken.after], ['Thesis Checker · Agent', 'Thesis Checker · Agent team'])
    const folder = changed.find((f) => f.key === 'project')
    assert.match(folder.before, /Thesis.*\/work\/a/)
    assert.match(folder.after, /Thesis.*\/work\/b/)
    for (const path of [undefined, '/work/shared']) {
      const field = review([project('p-1', path), project('p-2', path)]).find((f) => f.key === 'project')
      assert.match(field.before, /p-1/)
      assert.match(field.after, /p-2/)
    }
  })

  test('moving a report or team into Chat uses Chat web access in both directions', () => {
    for (const definition of [MONDAY, WEEKLY]) {
      const [report, chat] = agentRoutineRows([
        { ...definition, chat: undefined, network: false },
        { ...definition, chat: MONDAY.chat, network: false },
      ])
      const web = (before, after, raises) => chatSetup(before, after, raises, names).fields.find((f) => f.key === 'web')
      assert.deepEqual(web(report, chat, ['web']), { key: 'web', before: 'Not allowed', after: 'As in Chat', raised: true })
      assert.deepEqual(web(chat, report, []), { key: 'web', before: 'As in Chat', after: 'Not allowed', raised: false })
    }
  })

  test('a webhook review shows the new terms, web access and team limits without its address', () => {
    const after = { ...WEEKLY, network: true, trigger: { kind: 'webhook', hook: 'not-for-the-card',
      filters: [{ path: 'body.action', op: 'equals', value: 'opened' }] },
      guards: { max_open_prs: 3, quota_reserve_pct: 25, max_followups: 2, allowed_paths: ['src/**'], create_draft_pr: false, backoff_max_failures: 3 },
      events: { types: ['pr_review'], cooldown_seconds: 300 },
    }
    const [row] = agentRoutineRows([after])
    const review = chatSetup(null, row, ['web', 'webhook'], names)
    assert.deepEqual(review.fields.filter(({ raised }) => raised).map(({ key, after }) => [key, after]),
      [['web', 'Allowed'], ['webhook', 'body.action equals opened']])
    assert.match(review.fields.find(({ key }) => key === 'guards').after, /src\/\*\*/)
    assert.match(review.fields.find(({ key }) => key === 'events').after, /PR review/)
    assert.doesNotMatch(JSON.stringify(review), /not-for-the-card/)
  })

  test('a run in Chat leads to its conversation, before and after it ends', () => {
    const running = fold({ ...MONDAY, status: { active: 'r-1', active_chat: { thread_id: 't-1' } } })
    assert.deepEqual([running.running, running.threadId], [true, 't-1'])
    assert.deepEqual([fold({ ...MONDAY, status: { last_thread: 't-1' } })].map((card) => [card.running, card.threadId]), [[false, 't-1']])
  })
})

/* ── 읽기와 단추 ─────────────────────────────────────────────────── */

const FRONTEND = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const LIVE = ['refreshRegistry', 'refreshTeams', 'refreshProjects', 'commitAgentRoutine']
const API = 'export const api=new Proxy({},{get:(_,name)=>(...a)=>globalThis.__routines[name](...a)})'
const STUBS = {
  api: API,
  liveData: LIVE.map((name) => `export const ${name}=(...a)=>globalThis.__routines.${name}(...a)`).join(';'),
  placeOpener: 'export const chatShownNow=()=>true;export const subscribeChatShown=()=>()=>{}',
}
async function load(file = 'routineCards.js') {
  const { outputFiles } = await build({
    entryPoints: [path.join(FRONTEND, 'src/features/chat', file)], bundle: true, format: 'esm', platform: 'node', write: false, external: ['react'],
    plugins: [{ name: 'stubs', setup(b) {
      b.onResolve({ filter: /(?:\/api|liveData|placeOpener)\.js$/ }, ({ path: id }) => ({ path: path.basename(id, '.js'), namespace: 'stub' }))
      b.onLoad({ filter: /.*/, namespace: 'stub' }, ({ path: id }) => ({ contents: STUBS[id] }))
    } }],
  })
  const text = outputFiles[0].text.replace(/from ?"react"/g, `from "${import.meta.resolve('react')}"`)
  return import(`data:text/javascript;base64,${Buffer.from(text).toString('base64')}#${Math.random()}`)
}
const settle = async () => { for (let i = 0; i < 40; i += 1) await Promise.resolve() }

describe('how the card reads and what it presses', () => {
  let saved
  let sent
  let off
  let routineCards
  beforeEach(async () => {
    saved = MONDAY
    sent = []
    globalThis.__routines = {
      routines: async () => ({ routines: [WEEKLY, saved].filter(Boolean) }),
      enableRoutine: async (id, on) => { sent.push(['enable', id, on]); saved = { ...MONDAY, enabled: on, status: { next_run: '2026-12-28T09:00:00+09:00' } }; return saved },
      runRoutine: async (id) => { sent.push(['run', id]); saved = { ...saved, status: { active: 'r-1', active_chat: { thread_id: 't-1' } } }; return { status: 'running', thread_id: 't-1' } },
      refreshRegistry: async () => ({ roster: ROSTER, models: [] }), refreshTeams: async () => ({ rows: [] }), refreshProjects: async () => ({ projects: [{ project_id: 'p-1', name: 'thesis' }] }),
      commitAgentRoutine: async (id, row) => { sent.push(['commit', id, row.enabled]) },
    }
    ;({ routineCards } = await load())
  })
  afterEach(() => { off?.(); off = null; delete globalThis.__routines })
  const watch = async (id) => {
    const source = routineCards.follow(id)
    off = source.subscribe(() => {})
    await settle()
    return source
  }

  const requestId = 'sur_' + 'a'.repeat(32)
  const view = (over = {}) => ({
    id: requestId, kind: 'routine', state: 'pending', change: 'create', thread_id: 'chat-1',
    before: null, after: { ...MONDAY, enabled: true, consent: 'separate' },
    problem: null, mark: 'first', raises: [], ...over,
  })
  const followSetup = async (read) => {
    globalThis.__routines.setupRequest = read
    const source = routineCards.setup(requestId, MONDAY.id, 'chat-1')
    off = source.subscribe(() => {})
    await settle()
    return source
  }

  test('only a press on the review sends its mark, and the applied card follows the saved routine', async () => {
    const next = view()
    saved = null
    const source = await followSetup(async () => next)
    const card = source.current()
    assert.equal(card.choices, null)
    await assert.rejects(source.choose({ permission: 'auto' }))
    assert.equal(card.turnsOn, true)
    assert.equal(card.create, true)
    assert.equal(card.routine.task, TASK)
    assert.doesNotMatch(JSON.stringify(card), /mark|consent|first|separate/)
    assert.deepEqual(sent, [])
    globalThis.__routines.approveSetup = async (id, seen) => {
      sent.push([id, seen])
      saved = { ...next.after, status: { next_run: '2026-12-28T09:00:00+09:00' } }
      return { ...next, state: 'applied' }
    }
    await source.decide(card, 'approve')
    assert.deepEqual(sent, [[requestId, 'first'], ['commit', MONDAY.id, true]])
    assert.deepEqual(source.current(), { state: 'applied' })
    off()
    assert.equal((await watch(MONDAY.id)).current().next, saved.status.next_run)
    await assert.rejects(source.decide(card, 'approve'))
    assert.equal(sent.length, 2)
  })

  const choices = { permission: ['plan', 'ask', 'edits', 'auto'], runtime_seconds: [900, 1800, 3600, 7200, 14400, 28800] }
  const preview = (set = {}, asked = 'original') => view({
    choices, asked_mark: asked, mark: [asked, set.permission, set.runtime_seconds].filter(Boolean).join('-'),
    after: { ...MONDAY, enabled: true, chat: { ...MONDAY.chat, permission: set.permission ?? 'ask' },
      limits: { runtime_seconds: set.runtime_seconds ?? 3600 } },
    raises: set.permission === 'auto' ? ['permission'] : [],
    warnings: set.runtime_seconds === 14400 ? ['Long run'] : [],
  })

  test('only the latest reviewed combination can be approved, even when previews finish backwards', async () => {
    const requests = []
    const source = await followSetup(async (id, set) => {
      if (!set) return preview()
      const { promise, resolve } = Promise.withResolvers()
      requests.push({ set, finish: () => resolve(preview(set)) })
      return promise
    })
    globalThis.__routines.approveSetup = async (...args) => { sent.push(args); return { state: 'applied', after: preview().after } }
    const old = source.current()
    assert.equal(old.choices.permission.value, 'ask')
    assert.deepEqual(old.choices.permission.options.map((o) => o.label), ['Plan', 'Supervised', 'Auto-accept edits', 'Auto'])
    assert.deepEqual(old.choices.time_limit.options[4], { value: 14400, label: '4 hours' })
    const first = source.choose({ permission: 'auto' })
    await assert.rejects(source.decide(old, 'approve'))
    const last = source.choose({ runtime_seconds: 14400 })
    await assert.rejects(source.decide(old, 'approve'))
    assert.deepEqual(sent, [])
    const set = { permission: 'auto', runtime_seconds: 14400 }
    assert.deepEqual(requests.map((r) => r.set), [{ permission: 'auto' }, set])
    requests[1].finish()
    await last
    const shown = source.current()
    assert.equal(shown.revision, old.revision)
    assert.equal(shown.choices.time_limit.value, 14400)
    assert.deepEqual(shown.warnings, ['Long run'])
    assert.deepEqual(shown.fields.filter((f) => f.raised).map((f) => f.after), ['Auto'])
    requests[0].finish()
    await first
    assert.equal(source.current(), shown)
    await assert.rejects(source.decide(old, 'approve'))
    await source.decide(shown, 'approve')
    assert.deepEqual(sent[0], [requestId, 'original-auto-14400', set])
  })

  test('a refused choice keeps the reviewed settings and refresh uses them until the request changes', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    let asked = 'original'
    const reads = []
    const source = await followSetup(async (id, set) => {
      reads.push(set)
      if (set?.runtime_seconds) throw Object.assign(new Error('Choose a shorter time limit'), { status: 422 })
      return preview(set, asked)
    })
    await source.choose({ permission: 'edits' })
    const shown = source.current()
    await assert.rejects(source.choose({ runtime_seconds: 14400 }), /Choose a shorter time limit/)
    assert.equal(source.current(), shown)
    t.mock.timers.tick(10_000)
    await settle()
    assert.deepEqual(reads, [undefined, { permission: 'edits' }, { permission: 'edits', runtime_seconds: 14400 }, { permission: 'edits' }])
    assert.equal(source.current(), shown)
    asked = 'changed'
    t.mock.timers.tick(10_000)
    await settle()
    assert.equal(source.current().revision, shown.revision + 1)
    assert.equal(source.current().choices.permission.value, 'edits')
    const gate = Promise.withResolvers()
    globalThis.__routines.approveSetup = async (...args) => { sent.push(args); await gate.promise; return { state: 'applied', after: preview().after } }
    const approving = source.decide(source.current(), 'approve')
    await assert.rejects(source.choose({ permission: 'ask' }))
    gate.resolve()
    await approving
    assert.deepEqual(sent[0], [requestId, 'changed-edits', { permission: 'edits' }])
  })

  test('a conflict reviews the same picks again, even if the chosen label did not change', async () => {
    let asked = 'first'
    const source = await followSetup(async (id, set) => preview(set, asked))
    const set = { runtime_seconds: 7200 }
    await source.choose(set)
    const reviewed = source.current()
    globalThis.__routines.approveSetup = async (...args) => {
      sent.push(args)
      if (sent.length === 1) {
        asked = 'second'
        throw Object.assign(new Error('The settings changed'), { status: 409 })
      }
      return { state: 'applied', after: preview(set, asked).after }
    }
    await assert.rejects(source.decide(reviewed, 'approve'), { changed: true })
    await assert.rejects(source.decide(reviewed, 'approve'), { changed: true })
    const latest = source.current()
    assert.equal(latest.revision, reviewed.revision + 1)
    assert.deepEqual(latest.fields, reviewed.fields)
    await source.decide(latest, 'approve')
    assert.deepEqual(sent.slice(0, 2), [[requestId, 'first-7200', set], [requestId, 'second-7200', set]])
  })

  test('when a refresh rejects an earlier pick the new request is reviewed without the unavailable override', async () => {
    let capped = false
    const source = await followSetup(async (id, set) => {
      if (!capped) return preview(set)
      if (set?.permission) throw Object.assign(new Error('Choose a lower permission'), { status: 422 })
      return { ...preview(set, 'capped'), choices: { ...choices, permission: ['plan', 'ask'] } }
    })
    await source.choose({ permission: 'auto', runtime_seconds: 7200 })
    const previous = source.current()
    capped = true
    source.retry()
    await settle()
    const current = source.current()
    assert.equal(current.state, 'pending')
    assert.equal(current.choices.permission.value, 'ask')
    assert.equal(current.choices.time_limit.value, 7200)
    assert.equal(current.revision, previous.revision + 1)
    await assert.rejects(source.decide(previous, 'approve'))
    globalThis.__routines.approveSetup = async (...args) => { sent.push(args); return { state: 'applied', after: preview().after } }
    await source.decide(current, 'approve')
    assert.deepEqual(sent[0], [requestId, 'capped-7200', { runtime_seconds: 7200 }])
  })

  test('a change behind a failed read still asks for another review, and a mere failure does not', async () => {
    let asked = 'original'
    let down = false
    const source = await followSetup(async (id, set) => {
      if (down) throw Object.assign(new Error('Nabla is restarting'), { status: 503 })
      return preview(set, asked)
    })
    const fail = async () => {
      down = true
      source.retry()
      await settle()
      assert.deepEqual(source.current(), { state: 'failed' })
      down = false
    }
    await source.choose({ permission: 'edits' })
    const reviewed = source.current()
    await fail()
    source.retry()
    await settle()
    assert.deepEqual(source.current(), reviewed)
    await fail()
    asked = 'changed'
    source.retry()
    await settle()
    assert.equal(source.current().revision, reviewed.revision + 1)
    assert.equal(source.current().choices.permission.value, 'edits')
  })

  test('a note that changes only for the picked value asks for another review', async () => {
    let note = 'Runs may stop'
    const source = await followSetup(async (id, set) => {
      const read = preview(set)
      return set ? { ...read, warnings: [note], mark: `${read.mark}-${note}` } : read
    })
    const first = source.current()
    await source.choose({ permission: 'edits' })
    const reviewed = source.current()
    assert.equal(reviewed.revision, first.revision)
    source.retry()
    await settle()
    assert.equal(source.current(), reviewed)
    note = 'Runs only read files'
    source.retry()
    await settle()
    assert.deepEqual(source.current().warnings, [note])
    assert.equal(source.current().revision, reviewed.revision + 1)
  })

  test('an approval whose pick became unavailable asks for another review', async () => {
    const gone = () => Object.assign(new Error('This choice is unavailable for this routine.'), { status: 422 })
    let capped = false
    const source = await followSetup(async (id, set) => {
      if (capped && set) throw gone()
      return preview(set, capped ? 'capped' : 'original')
    })
    await source.choose({ permission: 'auto' })
    const reviewed = source.current()
    globalThis.__routines.approveSetup = async () => { capped = true; throw gone() }
    await assert.rejects(source.decide(reviewed, 'approve'), { changed: true })
    assert.equal(source.current().choices.permission.value, 'ask')
    assert.equal(source.current().revision, reviewed.revision + 1)
  })

  test('a time the agent asked for stays on offer beside the usual ones', async () => {
    const source = await followSetup(async () => view({
      after: { ...MONDAY, limits: { runtime_seconds: 5400 } }, choices: { ...choices, runtime_seconds: [3600, 5400, 7200] },
    }))
    const { value, options } = source.current().choices.time_limit
    assert.equal(value, 5400)
    assert.deepEqual(options.map((o) => o.label), ['1 hour', '90 minutes', '2 hours'])
  })

  test('a report only offers time, and a decline locks it', async () => {
    const source = await followSetup(async () => view({ after: { ...MONDAY, chat: undefined }, choices: { runtime_seconds: [3600, 7200] } }))
    assert.deepEqual(Object.keys(source.current().choices), ['time_limit'])
    await assert.rejects(source.choose({ permission: 'auto' }))
    await assert.rejects(source.choose({ runtime_seconds: 14 }))
    await assert.rejects(source.choose({ task: 'Another task' }))
    const gate = Promise.withResolvers()
    globalThis.__routines.declineSetup = async () => { await gate.promise; return { state: 'declined' } }
    const declining = source.decide(source.current(), 'decline')
    await assert.rejects(source.choose({ runtime_seconds: 7200 }))
    gate.resolve()
    await declining
    await assert.rejects(source.choose({ runtime_seconds: 7200 }))
  })

  test('only a new mark advances the review, even when names refresh or the summary stays the same', async () => {
    const next = view()
    const source = await followSetup(async () => next)
    const initial = source.current()
    globalThis.__routines.refreshRegistry = async () => ({ roster: [{ ...ROSTER[0], name: 'Reader' }] })
    source.retry()
    await settle()
    assert.equal(source.current().routine.owner.name, 'Reader')
    assert.equal(source.current().revision, initial.revision)
    next.mark = 'another'
    source.retry()
    await settle()
    assert.equal(source.current().revision, initial.revision + 1)
    assert.doesNotMatch(JSON.stringify(source.current()), /another/)
  })

  test('409 reads the new settings and waits for another press, including after a background refresh', async () => {
    let next = view()
    const source = await followSetup(async () => next)
    const first = source.current()
    globalThis.__routines.approveSetup = async (id, seen) => {
      sent.push([id, seen])
      if (seen !== next.mark) throw Object.assign(new Error('The settings changed. Review the request again.'), { status: 409 })
      return { ...next, state: 'applied' }
    }
    next = view({ mark: 'second', after: { ...MONDAY, task: { template: 'A different task' } } })
    await assert.rejects(source.decide(first, 'approve'), { message: /settings changed/, changed: true })
    assert.equal(source.current().routine.task, 'A different task')
    assert.deepEqual(sent, [[requestId, 'first']])
    const second = source.current()
    next = { ...next, mark: 'third' }
    source.retry()
    await settle()
    await assert.rejects(source.decide(second, 'approve'))
    assert.equal(sent.length, 1)
    await source.decide(source.current(), 'approve')
    assert.deepEqual(sent[1], [requestId, 'third'])
  })

  test('an update shows the before and after with raises, and declining leaves the saved definition alone', async () => {
    const before = { ...MONDAY, enabled: true }
    const after = { ...before, chat: { ...before.chat, permission: 'auto' }, limits: { runtime_seconds: 14400 } }
    const next = view({ change: 'update', before, after, raises: ['permission', 'time_limit'] })
    saved = before
    const source = await followSetup(async () => next)
    const card = source.current()
    assert.equal(card.turnsOn, false)
    assert.deepEqual(card.fields.filter((field) => field.before !== field.after), [
      { key: 'permission', before: 'Supervised', after: 'Auto', raised: true },
      { key: 'time_limit', before: '1 hour', after: '4 hours', raised: true },
    ])
    globalThis.__routines.declineSetup = async (...args) => { sent.push(args); return { ...next, state: 'declined' } }
    await source.decide(card, 'decline')
    assert.deepEqual(sent, [[requestId]])
    assert.deepEqual(source.current(), { state: 'declined' })
    assert.equal(saved, before)
  })

  test('only the local review supplies warnings, with none on older servers', async () => {
    const next = view()
    const source = await followSetup(async () => next)
    assert.deepEqual(source.current().warnings, [])
    next.warnings = ['Project paused', 'Daily limit reached']
    source.retry()
    await settle()
    assert.deepEqual(source.current().warnings, next.warnings)
    assert.equal(source.current().problem, null)
  })

  test('a blocked review can only be declined, even if the server includes a mark', async () => {
    const source = await followSetup(async () => view({ problem: 'Choose an agent first' }))
    const card = source.current()
    assert.equal(card.problem, 'Choose an agent first')
    await assert.rejects(source.decide(card, 'approve'), /Cannot approve/)
    globalThis.__routines.declineSetup = async () => ({ state: 'declined' })
    await source.decide(card, 'decline')
    assert.equal(source.current().state, 'declined')
  })

  test('a reference from a different conversation or routine never opens the review', async () => {
    for (const over of [{ thread_id: 'other' }, { after: WEEKLY }, { id: 'another' }, { mark: null }]) {
      const source = await followSetup(async () => view(over))
      assert.equal(source.current(), null)
      off()
    }
  })

  test('a lost decision answer settles when the fresh read already has that state', async () => {
    let state = 'pending'
    const source = await followSetup(async () => view({ state }))
    const card = source.current()
    globalThis.__routines.approveSetup = async () => { throw new TypeError('Failed to fetch') }
    await assert.rejects(source.decide(card, 'approve'))
    assert.equal(source.current().state, 'pending')
    globalThis.__routines.approveSetup = async () => { state = 'applied'; throw Object.assign(new Error('boom'), { status: 500 }) }
    await source.decide(source.current(), 'approve')
    assert.deepEqual(source.current(), { state: 'applied' })
    assert.deepEqual(sent, [['commit', MONDAY.id, true]])
    off()

    const declineId = 'sur_' + 'b'.repeat(32)
    let declineState = 'pending'
    globalThis.__routines.setupRequest = async () => view({ id: declineId, state: declineState })
    const declining = routineCards.setup(declineId, MONDAY.id, 'chat-1')
    off = declining.subscribe(() => {})
    await settle()
    globalThis.__routines.declineSetup = async () => { declineState = 'declined'; throw new TypeError('Failed to fetch') }
    await declining.decide(declining.current(), 'decline')
    assert.deepEqual(declining.current(), { state: 'declined' })
    off()

    const conflictId = 'sur_' + 'c'.repeat(32)
    let conflictState = 'pending'
    globalThis.__routines.setupRequest = async () => view({ id: conflictId, state: conflictState })
    const conflicted = routineCards.setup(conflictId, MONDAY.id, 'chat-1')
    off = conflicted.subscribe(() => {})
    await settle()
    globalThis.__routines.approveSetup = async () => {
      conflictState = 'applied'
      throw Object.assign(new Error('Already decided'), { status: 409 })
    }
    await assert.rejects(conflicted.decide(conflicted.current(), 'approve'))
  })

  test('the card follows the Routine, and stands still while nothing changed', async () => {
    const source = await watch('monday_check')
    const { name, owner, on } = source.current()
    assert.deepEqual([name, owner.name, on], ['Monday thesis check', 'Thesis Checker', false])
    const before = source.current()
    routineCards.follow('monday_check').subscribe(() => {})()
    await settle()
    assert.equal(source.current(), before)
    assert.equal(routineCards.follow('monday_check'), source)
  })

  test('turning it on is the same step as in Routines, and the card shows it at once', async () => {
    const source = await watch('monday_check')
    await routineCards.turnOn('monday_check')
    assert.deepEqual(sent, [['enable', 'monday_check', true], ['commit', 'monday_check', true]])
    assert.deepEqual([source.current().on, source.current().next], [true, '2026-12-28T09:00:00+09:00'])
  })

  test('running it once leads to its conversation', async () => {
    const source = await watch('monday_check')
    await routineCards.run('monday_check')
    assert.deepEqual([sent, source.current().running, source.current().threadId], [[['run', 'monday_check']], true, 't-1'])
  })

  test('a refusal reaches the card in one plain line', async () => {
    await watch('monday_check')
    globalThis.__routines.enableRoutine = async () => { throw Object.assign(new Error('Choose an agent first'), { status: 409 }) }
    await assert.rejects(routineCards.turnOn('monday_check'), { message: /^Couldn't turn on this routine — choose an agent first$/ })
    globalThis.__routines.runRoutine = async () => ({ status: 'skipped', reason: 'disabled_owner' })
    await assert.rejects(routineCards.run('monday_check'), (error) => error.message.length > 0 && !error.message.includes('_'))
  })

  test('what an agent changed while the person was reading is not turned on, and the card shows it', async () => {
    saved = { ...MONDAY, consent: 'read-this' }
    const source = await watch('monday_check')
    saved = { ...MONDAY, consent: 'not-this', task: { template: 'Delete the old branches.' } }
    globalThis.__routines.enableRoutine = async (id, on, signal, seen) => {
      sent.push([id, on, seen])
      if (seen !== saved.consent) throw Object.assign(new Error('It was just changed, so read it again first'), { status: 409 })
      saved = { ...saved, enabled: on }
      return saved
    }
    await assert.rejects(routineCards.turnOn('monday_check'), { message: "Couldn't turn on this routine — it was just changed, so read it again first" })
    assert.deepEqual([source.current().on, source.current().task], [false, 'Delete the old branches.'])
    await routineCards.turnOn('monday_check')                                     // 이제 본 것이다
    assert.deepEqual([source.current().on, sent.filter(([id]) => id === 'monday_check')], [true, [['monday_check', true, 'read-this'], ['monday_check', true, 'not-this']]])
    globalThis.__routines.runRoutine = async (id, signal, seen) => { sent.push(['run', seen]); return { status: 'running', thread_id: 't-1' } }
    await routineCards.run('monday_check')
    assert.deepEqual(sent.at(-1), ['run', 'not-this'])
  })

  test("a deleted Routine, and one of another computer, is null", async () => {
    saved = null
    assert.equal((await watch('monday_check')).current(), null)
  })
})

/* ── 프로젝트가 스스로 시작하는 것(D890) ─────────────────────────── */

describe('how the question about a project is read and answered', () => {
  const APP = 'C:/work/app'
  let views
  let read
  let sent
  let offs
  let folderTrust
  const returnToWindow = () => window.dispatchEvent(new Event('focus'))
  beforeEach(async () => {
    views = { [APP]: { things: ['hook'] }, 'C:/work/app/web': { things: ['hook', 'server'] } }
    read = []
    sent = []
    offs = []
    globalThis.window = new EventTarget()
    globalThis.__routines = { engine: {
      folderTrust: async (folder) => { read.push(folder); if (!views[folder]) throw Object.assign(new Error('This folder is not there'), { status: 404 }); return views[folder] },
      answerFolderTrust: async (...args) => { sent.push(args); return {} },
    } }
    STUBS.api = 'export const api=globalThis.__routines'
    ;({ folderTrust } = await load('folderTrust.js'))
  })
  afterEach(() => { for (const off of offs) off(); STUBS.api = API; delete globalThis.__routines; delete globalThis.window })
  const watch = async (folder) => {
    const source = folderTrust.follow(folder)
    offs.push(source.subscribe(() => {}))
    await settle()
    return source
  }

  test('a folder is read when a page shows it and when the person comes back to the window, not in between', async () => {
    const source = await watch(APP)
    assert.deepEqual([read, source.current().data], [[APP], { things: ['hook'] }])
    assert.equal(folderTrust.follow(APP), source)
    const second = source.subscribe(() => {})
    await settle()
    read.length = 0
    returnToWindow()
    await settle()
    assert.deepEqual(read, [APP])                                                 // 보는 화면이 둘이어도 한 번
    second()
    returnToWindow()
    await settle()
    assert.deepEqual(read, [APP, APP])                                            // 하나가 닫혀도 남은 화면을 위해 읽는다
    offs.pop()()
    returnToWindow()
    await settle()
    assert.deepEqual(read, [APP, APP])                                            // 보는 화면이 없으면 읽지 않는다
  })

  test('a read that fails later keeps what was seen, and one that never worked shows nothing', async () => {
    const source = await watch(APP)
    delete views[APP]
    returnToWindow()
    await settle()
    assert.deepEqual([source.current().phase, source.current().data], ['ready', { things: ['hook'] }])
    assert.deepEqual([(await watch('C:/gone')).current().phase, folderTrust.follow('C:/gone').current().data], ['failed', null])
  })

  test('an answer goes to the server as the card showed it, and every folder on screen is read again', async () => {
    const app = await watch(APP)
    const web = await watch('C:/work/app/web')
    folderTrust.follow('C:/work/other')
    read.length = 0
    views = { [APP]: { things: [] }, 'C:/work/app/web': { things: ['server'] } }
    await folderTrust.answer(APP, ['hook-1'], true)
    assert.deepEqual([sent, read.sort()], [[[APP, ['hook-1'], true]], [APP, 'C:/work/app/web']])
    assert.deepEqual([app.current().data, web.current().data], [{ things: [] }, { things: ['server'] }])
  })

  test('an answer to a project that changed is refused in one line, and the card shows what is there now', async () => {
    const source = await watch(APP)
    globalThis.__routines.engine.answerFolderTrust = async () => {
      views[APP] = { things: ['hook', 'evil'] }
      throw Object.assign(new Error('It changed, so look at it again'), { status: 409, detail: 'It changed, so look at it again' })
    }
    await assert.rejects(folderTrust.answer(APP, ['hook-1'], true), { message: "Couldn't save your answer — it changed, so look at it again" })
    assert.deepEqual(source.current().data, { things: ['hook', 'evil'] })
  })
})
