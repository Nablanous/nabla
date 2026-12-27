// 채팅에서 저장한 Routine 의 카드(D823) - Routines 화면의 줄이 카드의 값으로 접히는가(lib/chatRoutine.js), 그 값을 읽고 사람의 단추를 보내는가(features/chat/routineCards.js).
import assert from 'node:assert/strict'
import path from 'node:path'
import test, { afterEach, beforeEach, describe } from 'node:test'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { chatRoutine } from '../../src/lib/chatRoutine.js'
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
      when: 'Every Monday at 09:00', permission: 'Supervised', task: TASK, on: false, running: false, next: null, threadId: null,
    })
    assert.deepEqual(facts, [
      { title: 'Agent', text: 'Thesis Checker' }, { title: 'Task', text: TASK }, { title: 'Schedule', text: 'Every Monday at 09:00 · Asia/Seoul' }, { title: 'Model', text: 'Claude Opus 5.6 · High' },
      { title: 'Permission', text: 'Supervised' }, { title: 'Project', text: 'thesis · New worktree' }, { title: 'Thread', text: 'New thread each run' },
      { title: 'Report', text: 'When the result changes' },
    ])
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
    const card = fold({ ...care, chat: { permission: 'edits', conversation: 'new', worktree: true } })
    assert.deepEqual([card.owner, card.permission], [{ kind: 'team', id: 'care', name: 'Care team', driver: null }, 'Auto-accept edits'])
    assert.deepEqual(card.facts.map(({ title, text }) => (title === 'Task' ? title : `${title}: ${text}`)), [
      'Agent team: Care team', 'Task', 'Schedule: Every Monday at 08:00 · Asia/Seoul', 'Permission: Auto-accept edits',
      'Project: thesis · New worktree', 'Thread: New thread each run', 'Report: After every run'])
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
const STUBS = {
  api: 'export const api=new Proxy({},{get:(_,name)=>(...a)=>globalThis.__routines[name](...a)})',
  liveData: LIVE.map((name) => `export const ${name}=(...a)=>globalThis.__routines.${name}(...a)`).join(';'),
  placeOpener: 'export const chatShownNow=()=>true;export const subscribeChatShown=()=>()=>{}',
}
async function load() {
  const { outputFiles } = await build({
    entryPoints: [path.join(FRONTEND, 'src/features/chat/routineCards.js')], bundle: true, format: 'esm', platform: 'node', write: false, external: ['react'],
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
